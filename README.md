# Sinew - AI-guided EMS finger control

Sinew listens for a wake phrase, sends one webcam frame and the spoken request to Claude, and gets back a JSON plan of finger commands. The commands go app -> HTTP bridge -> USB serial -> Arduino, which switches three relays, one per finger (index, middle, pinky). The relays, a TENS/EMS unit and the electrode pads are in the hardware list below.

Primary demo, from the original README: "grab the object" - all three fingers curl to grasp something in view. Two more modes, piano and sign, skip Claude and send a song name or a word straight to the firmware.

![Overview: microphone audio and webcam frames go into the app, the orchestrator asks Claude for a plan and sends it through the serial bridge to the Arduino firmware and the relays](docs/figures/overview.svg)

*Figure 1 - the path of one request with the defaults in `config.yaml`: the app and the serial bridge are two processes on one computer with a local webcam. The dashed path is the camera on a Raspberry Pi instead (`SINEW_CAMERA_URL`).*

## Setup & Run

Three things have to be up: the firmware on the Arduino, the serial bridge, and the app.

### Firmware

1. Open `firmware/sinew_ems/sinew_ems.ino` in the Arduino IDE, select the board (Uno or Micro) and port, upload
2. Open the serial monitor at 115200 baud with the line ending set to newline (the sketch acts on `\n`) - it should print `READY`
3. Send `FINGER:INDEX:ON` - the reply is `OK` and the index relay should click. With nothing else sent, the firmware prints `AUTO-OFF` after 5 s and switches all three pins off

### Bridge and app

```bash
pip install -r requirements.txt
cp .env_empty .env        # then put ANTHROPIC_API_KEY in it

# terminal 1 - serial bridge, listens on 127.0.0.1:5001
cd hardware
python receiver.py

# terminal 2 - the app, from the repo root
python -m app.main
```

A window named `Sinew` opens with the camera feed, a state badge, the mode and the last transcript. It flashes red with `REFUSED` for 3 s when Claude refuses. Say `hey sinew` and then the request ("grab the cup"), or type the request into the app's terminal and press Enter.

- no Arduino at hand - `python tests/mock_receiver.py` answers `/stimulate`, `/stop`, `/status` and `/health` on port 5001, logs every request and never touches serial (it has no `/piano`, `/sign`, `/dance` or `/stress`)
- sounddevice or faster-whisper missing - the app prints `Voice disabled: typing fallback active.` and keeps the typed path
- no camera - startup stops with `startup failed: ...` (the camera is the first thing opened)
- model - `claude-sonnet-4-5-20250929` unless `SINEW_CLAUDE_MODEL` is set. The `.env_empty` template sets it to `claude-haiku-4-5-20251001`

Keys, with the `Sinew` window focused:

| Key | What it does |
|-----|--------------|
| `SPACE` | pauses the window and asks for a typed request in the terminal (a song name in piano mode, a word in sign mode) |
| `s` | stop - sets the abort flag and POSTs `/stop` |
| `g` `p` `l` | switch mode: grasp, piano, sign (ignored unless idle) |
| `d` | POSTs `/dance` - the firmware's built-in test pattern |
| `t` | POSTs `/stress` - the firmware's relay stress test |
| `q` `ESC` | quit. Shutdown aborts and POSTs `/stop` once more |

These commands are taken from `requirements.txt`, `.env_empty`, `hardware/README.md`, `tests/README.md`, the docstring of `app/main.py` and the original README. They were not re-run for this write-up.

### With a Raspberry Pi

The Pi can run the camera server and its own bridge (the original README plugs the Arduino's USB into the Pi and says the relays click once on boot). On the Pi:

```bash
sudo apt update && sudo apt install -y python3-opencv   # system OpenCV, avoids a long pip compile
cd pi/
pip3 install -r requirements.txt
bash install_systemd.sh      # installs and starts sinew-receiver.service (receiver.py only)
python3 frame_server.py      # camera server on port 5002, started by hand
```

Without systemd, run `python3 receiver.py` in a second terminal in `pi/`. From the laptop, check that both answer:

```bash
curl http://sinew.local:5001/health
curl http://sinew.local:5002/health
```

Then point the app at the Pi in `.env`: `SINEW_CAMERA_URL=http://sinew.local:5002` for the camera, `SINEW_RECEIVER_URL=http://sinew.local:5001` for the bridge. `pi/receiver.py` is a different bridge from `hardware/receiver.py` - see Issues & Special Notes.

### The laptop/ client

`laptop/` is the client the original README sets up for the Pi. Its setup, from there:

```bash
conda env create -f laptop/environment.yml
conda activate sinew-laptop
cp laptop/.env_empty laptop/.env    # then set ANTHROPIC_API_KEY
brew install portaudio              # macOS only, pyaudio needs it
```

`laptop/main.py` is empty, so this client has no single entry point. `brain.py`, `orchestrator.py`, `voice.py` and `test_hardware.py` in that folder each run on their own (`__main__` blocks). `test_hardware.py` walks through the Pi bridge's routes and waits for Enter before each step. Set `PI_HOST` before running it (the default is a fixed LAN address).

## How It Works

### One trigger

![State diagram: a trigger moves the orchestrator from IDLE through CAPTURING, PROCESSING, ACKNOWLEDGING and EXECUTING, and every state can drop back to IDLE](docs/figures/how-it-works.svg)

*Figure 2 - one grasp trigger in `app/orchestrator.py`. Each trigger gets its own worker thread. Piano and sign triggers skip straight to `EXECUTING`.*

- a trigger is the transcript after the wake phrase (`VoiceListener`) or a typed line (`ManualTrigger`, or `SPACE` in the window). All of them call `Orchestrator.on_trigger()`. If the state is not `IDLE` the trigger is dropped, not queued
- `CAPTURING` - takes the newest frame from the grabber thread and encodes it as JPEG (quality 80), base64
- `PROCESSING` - `plan_grasp()` sends the image and `User said: <transcript>` to Claude with `prompts/system_prompt.txt` as the system prompt (`max_tokens=500`). One retry with an extra "JSON only" line if the reply does not parse or the API errors
- `ACKNOWLEDGING` - speaks the acknowledgement through pyttsx3 (prints `[TTS] ...` without it). A refusal or an empty command list ends here. Otherwise it waits `abort_window_ms` (500 ms) so `s` can still cancel
- `EXECUTING` - one `POST /stimulate` per command. `duration_ms` is first multiplied by the confidence scale: high 1.0, medium 0.75, low 0.5. A non-200 answer or a network error calls `abort()`
- `abort()` can come from any thread: it sets a flag the worker checks between steps, POSTs `/stop`, and puts the state back to `IDLE`

### Voice

- wake phrase - every 500 ms faster-whisper (`base` model, CPU) transcribes the last 3 s of microphone audio and looks for `hey sinew` in the text
- request - after the wake phrase it records until 1.5 s of silence (RMS under `vad_threshold`, 500, in 100 ms windows) or 6 s, transcribes that, and fires the trigger
- transcription runs locally (`laptop/voice.py` sends audio to Google's speech API instead)

### What Claude returns

Example 1 from `prompts/system_prompt.txt`:

```json
{"acknowledgement": "grabbing the cup with a cylindrical grip", "confidence": "high", "refusal": null,
 "commands": [{"finger": "INDEX", "action": "ON", "duration_ms": 400},
              {"finger": "MIDDLE", "action": "ON", "duration_ms": 400},
              {"finger": "PINKY", "action": "ON", "duration_ms": 400}]}
```

- `validate_response()` in `app/brain.py` drops the reply unless all four keys are there, `confidence` is `high`, `medium` or `low`, `refusal` and `commands` are not both set, there are at most 8 commands, and every command has a finger of `INDEX`, `MIDDLE` or `PINKY`, an action of `ON` or `OFF`, and an integer `duration_ms` from 0 to 1000
- three grips in the prompt - cylindrical (all three fingers, 400 ms), pinch (index + middle, 300 ms), lateral (middle + pinky, 350 ms)
- the prompt asks for a refusal on sharp or hot objects, an empty frame, a request that is not a grasp, and motions the system cannot produce

### Bridge and the stop path

![Sequence: a 400 ms index pulse goes through the bridge to the firmware, and a /stop during the pulse writes ALL:OFF without waiting for the command lock](docs/figures/stop-path.svg)

*Figure 3 - one 400 ms index pulse and a `/stop` that lands while it is running. Illustrative: traced from `hardware/receiver.py` and the firmware source, not captured from a run.*

- `hardware/receiver.py` is a Flask app on `127.0.0.1:5001` and the only process that opens the serial port. It finds the Arduino by USB vendor ID `0x2341` (or `SINEW_SERIAL_PORT`), opens it at 115200 baud and waits for `READY`
- `POST /stimulate` checks finger and action, caps `duration_ms` at 1000, sends `FINGER:<name>:<ON|OFF>` and answers as soon as the firmware acks. For a timed `ON` a background thread sleeps for the duration and then sends the matching `OFF`
- `POST /stop` sets an abort flag and writes `ALL:OFF` under `_wire_lock` only. It never takes `_cmd_lock`, so it does not queue behind a command that is still waiting for its ack. The pending auto-OFF is skipped
- a serial error or an empty ack gets one reconnect and one retry, then the request returns 503
- the other routes each map to one firmware command - `/piano`, `/sign`, `/chord`, `/dance`, `/seq`, `/stress`, `/rapid` - plus `/health` and `/status`. [hardware/README.md](hardware/README.md) has curl examples

### Firmware

`firmware/sinew_ems/sinew_ems.ino` reads newline-terminated ASCII at 115200 baud, upper-cases it, and writes pins D2 (index), D3 (middle) and D4 (pinky) through `PORTD` directly.

| Command | Does | Reply |
|---------|------|-------|
| `FINGER:INDEX:ON`, `FINGER:PINKY:OFF`, ... | one finger on or off | `OK` |
| `ALL:OFF`, `OFF` | all three off at once | `OFF` |
| `1` `2` `3`, `4` `5` `6`, `ALL` | legacy: one finger on, one finger off, all on | `OK` |
| `CHORD:<mask>:<ms>` | the fingers in a 3-bit mask together, at most 2000 ms | `OK`, then `CHORD:DONE` |
| `PIANO:<song>` | plays `MARY`, `HOTCROSS`, `SCALE`, `TRILL` or `ARPEGGIO` from note tables in flash | `PIANO:<song>`, then `PIANO:DONE` |
| `SIGN:<word>:<hold_ms>` | up to 12 letters, one finger pattern per letter, 200 ms gap | `SIGN:<word>`, then `SIGN:DONE` |
| `DANCE`, `SEQ:...`, `RAPID:...`, `STRESS` | test patterns | name, then `<name>:DONE` |

- any byte arriving on serial while a pattern is playing ends the pattern and switches everything off - this is how `/stop` cuts a song short
- a finger left on is forced off 5 s after the last ON (`MAX_ON 5000`), with `AUTO-OFF` printed
- unknown commands get no reply

### Modes

- grasp (default) - the Claude path above
- piano - the trigger text has to be a song name. `POST /piano`, no Claude call
- sign - the trigger text has to be letters only and is cut to 12. `POST /sign` with `hold_ms` 500, no Claude call. The firmware table is a 3-finger approximation of ASL: with three on/off fingers many letters share a pattern (A, C, E, M, N, O, S and T are all "fist")

### What limits a pulse

- prompt - at most 8 commands, 1000 ms each, and the refusal list
- validator - the same caps checked in code, so a reply that ignores the prompt is dropped
- orchestrator - confidence scaling, the 500 ms abort window, `abort()` on any bridge error
- bridge - `duration_ms` capped at 1000 again, auto-OFF thread, `/stop` on its own lock
- firmware - 5 s max-on timer, patterns end on any serial input
- hardware - a kill switch inline with the EMS unit's positive output (per the hardware list)

## What's In The Repo

- `app/` - the app: `main.py` (entry point, overlay window, keys), `orchestrator.py` (state machine), `brain.py` (Claude call and validation), `vision.py` (camera grabber, local or HTTP), `voice.py` (wake phrase, request capture, typed fallback), `state.py` (shared enums and dataclasses)
- `app/intent_detector.py`, `app/session_logger.py` - a confidence gate and a per-rep session report. Nothing else in the repo imports them
- `hardware/receiver.py` - the serial bridge the app talks to. `hardware/calibration_log.md` is a blank session template
- `firmware/sinew_ems/sinew_ems.ino` - the Arduino sketch
- `prompts/system_prompt.txt` - output contract, grips, confidence and refusal rules, 7 worked examples
- `calibration/stim_gui.py` - PyQt5 window for firing single fingers by hand while placing electrodes: duration slider (50-1000 ms), one button per finger, `GRAB ALL`, `PINCH`, a test sequence and `STOP ALL`. Run with `python3 calibration/stim_gui.py` after `pip install -r requirements-calibration.txt`. It defaults to `http://sinew.local:5001` and its status dot reads the `/health` reply of `pi/receiver.py`
- `pi/` - Raspberry Pi side: `frame_server.py` (webcam -> JPEG over HTTP at 640x480, port 5002), `receiver.py` (bridge with the legacy commands, port 5001), `install_systemd.sh`
- `laptop/` - the client from the original README (macro actions like `GRAB_ALL` and `PINCH`, Google speech recognition, wake phrase `hey operator`)
- `tests/` - pytest files, scripts that call the real Claude API, a mock receiver and six fixture photos
- `config.yaml`, `.env_empty`, `requirements*.txt` - settings and dependency lists

## Hardware

Carried over from the original README. The code only knows three output pins, so the parts were not checked for this write-up.

| Item | Description |
|------|-------------|
| TENS/EMS unit | Belifu dual-channel TENS/EMS device, Mode 15 |
| Relay modules | 3x 5V single-channel relay modules (active-LOW, opto-isolated) from AZKO 8-pack |
| Microcontroller | Arduino Uno or Arduino Micro |
| Edge computer | Raspberry Pi 4 or 5 |
| USB webcam | Any UVC-compatible webcam, 640x480 minimum |
| Electrode pads | 3x 1x3cm active pads + 1x 3x3cm ground pad, cut from stock gel pads |
| Kill switch | SPST toggle switch, wired inline with Belifu positive output |
| Jumper wires | Male-to-male and male-to-female for Arduino-to-relay connections |
| USB cables | USB-A to USB-B (Arduino), USB-A to micro/USB-C (webcam) |

Wiring: Arduino 5V -> relay VCC, Arduino GND -> relay GND, D2/D3/D4 -> relay IN. The pin numbers come from the sketch header (the original README said D4/D5/D6).

## Tests

- pytest files, no hardware or API key needed (22 test functions): `test_orchestrator.py` (state machine against an in-process mock on port 5999), `test_stop_priority.py` and `test_concurrent_stimulate.py` (the bridge with a fake serial link: `/stop` under 100 ms during a pulse, `/status` not blocked, auto-OFF order), `test_main.py` (startup and shutdown order), `test_voice_rms.py`. `test_orchestrator.py` and `test_main.py` call `pytest.main` on themselves when run as scripts
- `python tests/test_brain.py` - 8 cases over the fixture photos against the real Claude API, prints pass or fail per case. Needs `ANTHROPIC_API_KEY`
- `python tests/test_orchestrator_integration.py` - three real triggers through an `Orchestrator` with the mock receiver. Three Claude calls per run
- `tests/test_integration_mock.py` - one fixture through `plan_grasp()` and on to a mock receiver that has to be running on port 5001 already
- `python tests/fixtures/validate_fixtures.py` - checks the six photos are real JPEGs, not solid-colour placeholders (size over 10 KB, grayscale stddev of at least 15)
- `tests/measure_stop_latency.py` - times `/stop` during a 1000 ms pulse, 20 iterations on the fake serial link, against a 100 ms budget

## Troubleshooting

- Arduino not found - check `ls /dev/ttyACM* /dev/ttyUSB*`, unplug and replug. Pin the port with `SINEW_SERIAL_PORT=/dev/ttyACM0 python receiver.py` for `hardware/receiver.py`, or `SINEW_ARDUINO_PORT=/dev/ttyACM0 python3 receiver.py` for `pi/receiver.py`
- frame server returns 503 - no frame grabbed yet, the webcam is missing or busy. Check `ls /dev/video*`. Another index: `SINEW_CAMERA_INDEX=1 python3 frame_server.py`
- Claude key missing - `.env` in the repo root has to contain `ANTHROPIC_API_KEY` (the `laptop/` client reads `laptop/.env`). Test: `python3 -c "from dotenv import load_dotenv; load_dotenv(); import os; print(os.getenv('ANTHROPIC_API_KEY')[:8])"`
- relays not clicking - check the Arduino is powered (onboard LED on) and the wiring above, then send `FINGER:INDEX:ON` from the serial monitor
- wake phrase not picked up - `python -m app.voice --list-devices` lists the inputs. Pin one with `SINEW_AUDIO_INPUT` or `input_device` in `config.yaml`. For the `laptop/` client: `python3 -c "import speech_recognition as sr; print(sr.Microphone.list_microphone_names())"`, and it needs internet for Google speech recognition
- `AUTO-OFF` in the logs - expected 5 s after a timed pulse: `FINGER:<name>:OFF` does not reset the firmware's max-on timer, only an all-off does
- logs - serial traffic is in `hardware/logs/receiver.log` (`pi/logs/serial.log` for the Pi bridge), the app logs to `app/logs/`

## Optimizations Worth Doing Next (not done here)

No code was changed in this pass. The costs that matter here all need a change in timing or behaviour, or hardware to check against.

- `app/main.py` `run_overlay_loop()` - the loop is paced only by `cv2.waitKey(1)`, and every pass copies the frame twice (once in `get_latest_frame()`, again in `render_overlay()`) and redraws every label even when no new frame has arrived. At 1280x720 that is about 2.8 MB copied twice per pass. Redraw only on a new frame or state change, or drop one copy. Not done because it changes loop timing and the copy that `render_overlay()` documents
- `app/voice.py` `_wait_for_wake()` - runs faster-whisper over the whole 3 s window every 500 ms, speech or not (the module docstring already notes the CPU cost). Check `rms_int16()` on the newest 500 ms chunk first and skip the transcription when it is silent - an RMS over 8000 samples per tick in a quiet room. Catch: the threshold needs a real microphone to tune, and too high a value misses a quiet wake phrase
- `pi/frame_server.py` `CameraGrabber._grab_loop()` - sleeps 1/15 s after every read from a camera that was asked for 30 fps. Depending on the capture backend the unread frames queue up and the frame served gets older. Read at camera pace and encode every second frame, or ask for a buffer of 1. `/frame.mjpg` also re-sends the same JPEG when no new one arrived. Catch: only checkable on the Pi with the camera
- `tests/test_integration_mock.py` `main()` and the `__main__` block of `app/brain.py` - build a `VisionCapture()` just to call the static `load_file_as_b64()`. That opens the webcam and starts a grabber thread that is never released, and stops on a machine without a camera. Call `VisionCapture.load_file_as_b64()` directly, the way `tests/test_brain.py` does. Left alone because it changes what the scripts do on start
- `tests/fixtures/validate_fixtures.py` `check_one()` - turns each 1200x1600 photo into a Python list of 1.92 M values for `statistics.pstdev`. The 256-bin `gray.histogram()` gives the same stddev from 256 numbers. Catch: the last float digit can differ

## Issues & Special Notes

- this drives electrical stimulation on a person. The software limits how long a relay stays closed, not the intensity - `hardware/README.md` says that is set by hand on the EMS unit's dial. The kill switch in the hardware list is the one stop that does not depend on software
- grasp mode needs `ANTHROPIC_API_KEY` and a camera. Without the key the app still starts, the first grasp trigger fails in the worker and the state returns to `IDLE`. Piano and sign do not call Claude
- the stop is the `s` key. The spoken acknowledgement can say "say stop if wrong", but `app/voice.py` has no stop phrase (`laptop/voice.py` listens for "stop stop stop")
- `s` acts only while the orchestrator is busy. A song, a sign word, `d` and `t` are back in `IDLE` as soon as the firmware acks, so `s` does nothing while the pattern is still playing on the Arduino. Any new command ends the pattern, and so does quitting (shutdown always POSTs `/stop`)
- the sketch in the repo (v2.0) has one safety timer, the 5 s max-on. `hardware/README.md` and comments in `app/orchestrator.py` and `hardware/receiver.py` also describe a 3 s serial watchdog and a 2 s per-finger cap, which this sketch does not have. `watchdog_remaining_ms` in `/status` is a 3000 ms countdown kept by the bridge, not read from the firmware
- the two bridges differ. `hardware/receiver.py` binds `127.0.0.1`, sends `FINGER:...` at 115200 baud and has all the routes. `pi/receiver.py` binds `0.0.0.0`, sends the single-character commands the sketch lists as legacy at 9600 baud, holds `/stimulate` open for the whole pulse and has no `/piano`, `/sign`, `/chord`, `/stress` or `/rapid`. The sketch opens serial at 115200. Not clear from the code which bridge ran on the Pi
- settings - start the app from the repo root (`app/brain.py` opens `prompts/system_prompt.txt` relative to the working directory). Through `app.main`, `config.yaml` wins over `SINEW_WAKE_PHRASE`, `SINEW_WHISPER_MODEL`, `SINEW_WHISPER_DEVICE`, `SINEW_VAD_THRESHOLD` and `SINEW_CAMERA_INDEX`, so set those in `config.yaml`. The bridge does not load `.env`, so `SINEW_SERIAL_PORT` goes in its own shell

## Requirements

- Python - `requirements.txt` says it was tested against 3.12. `laptop/environment.yml` pins 3.10 for the `laptop/` client
- `requirements.txt` - flask, pyserial, opencv-python, numpy, anthropic, pyyaml, python-dotenv, requests, plus faster-whisper and sounddevice for voice and pyttsx3 for speech output (all three optional at runtime)
- `requirements-dev.txt` adds pytest and Pillow, `requirements-calibration.txt` adds PyQt5, `pi/requirements.txt` is flask and pyserial
- PortAudio for sounddevice (`apt install libportaudio2` on Linux, per `app/voice.py`)
- an Anthropic API key for grasp mode
- the Arduino IDE to flash the sketch, and the parts under Hardware

Right now `app/` with `hardware/receiver.py` is the path that `config.yaml` and the pytest files cover. `laptop/` talks to `pi/receiver.py`, which uses the single-character commands the sketch lists as legacy. Nothing here was run or checked on hardware for this write-up.
