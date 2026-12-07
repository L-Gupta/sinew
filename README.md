# Sinew

**Camera sees the object, voice names the intent, and electrical muscle stimulation (EMS) curls the right fingers to grasp it.**

Sinew is an assistive-grasping prototype built at StarkHacks 2026. It targets
people who can still decide to pick something up but cannot close their own
fingers, as after an upper motor neuron injury. A webcam looks at the table,
a wake phrase and a short spoken request say what the user wants, a vision
language model decides whether and how to assist, and an off-the-shelf
TENS/EMS unit, switched finger by finger through relays, does the actuation.

> **Hackathon prototype, not a medical device.** It has not been clinically
> evaluated or safety certified. Electrical stimulation can injure people.
> Do not use it on anyone without competent supervision, an independent
> physical kill switch, and the pre-session checks described in
> [Safety](#safety).

## How it works

```
 microphone ─► wake phrase + speech-to-text ─┐
                                              ▼
 webcam ─► frame ───────────────────► brain (Claude, one image + one transcript)
                                              │  JSON: acknowledgement, confidence,
                                              │        refusal | commands
                                              ▼
                        intent gate ─► confidence scaling ─► spoken acknowledgement
                                              │                (500 ms abort window)
                                              ▼
                        hardware bridge (Flask, HTTP) ─► Arduino ─► 3 relays ─► EMS unit ─► electrodes
```

| Layer | Role | Code |
|---|---|---|
| **Voice** | Continuous microphone listener with a wake phrase, voice-activity detection and `faster-whisper` transcription; a typed fallback when no mic is usable | [app/voice.py](app/voice.py) |
| **Vision** | Grabs the latest frame from a Pi webcam server over HTTP, or a local camera as a fallback | [app/vision.py](app/vision.py) |
| **Brain** | Sends one frame and one transcript to Claude, then validates the JSON reply against a strict contract | [app/brain.py](app/brain.py), [prompts/system_prompt.txt](prompts/system_prompt.txt) |
| **Intent gate** | A pure function that decides whether firing is safe: it blocks if the user is already closing their own fingers, and applies a confidence threshold | [app/intent_detector.py](app/intent_detector.py) |
| **Orchestrator** | State machine: idle → capturing → processing → acknowledging → executing, with a single abort path reachable from any thread | [app/orchestrator.py](app/orchestrator.py) |
| **Bridge** | Flask process that owns the Arduino serial port; everything above it talks HTTP | [hardware/receiver.py](hardware/receiver.py) |
| **Firmware** | Arduino sketch driving three relays by direct port manipulation | [firmware/sinew_ems/sinew_ems.ino](firmware/sinew_ems/sinew_ems.ino) |
| **Calibration** | Operator GUI for electrode placement, per-finger twitch checks, and a priority-stop check | [calibration/stim_gui.py](calibration/stim_gui.py) |

### The brain's contract

The model must answer with JSON only: a spoken acknowledgement under 15 words,
a confidence level, either a refusal or a command list, and never both.
Commands are limited to 8 per reply and 1,000 ms each, and the response is
validated before any of it reaches the hardware.

| Grip | Fingers | Typical objects | Default duration |
|---|---|---|---:|
| Cylindrical | index + middle + pinky | mug, bottle, can, jar | 400 ms |
| Pinch | index + middle | pen, marker, pill bottle | 300 ms |
| Lateral | middle + pinky | key, card, coin | 350 ms |

The prompt biases toward caution. It refuses sharp objects, hot objects, an
empty scene, requests that are not a grasp, and motions the system cannot
produce (rotation, squeeze-and-release, precise manipulation). When it is
uncertain it is told to prefer LOW confidence.

### Confidence scales the stimulation

Command durations are multiplied by the model's confidence before they are
sent: high 1.0, medium 0.75, low 0.5. After the spoken acknowledgement there
is a 500 ms window in which the user can abort. A second trigger that arrives
while work is in flight is dropped, never queued.

### Other modes

The firmware and bridge also support piano exercises (`MARY`, `HOTCROSS`,
`SCALE`, `TRILL`, `ARPEGGIO`), ASL fingerspelling of up to 12 letters,
simultaneous chords, and rapid-pulse and stress tests, through `/piano`,
`/sign`, `/chord`, `/dance`, `/seq`, `/rapid` and `/stress`. Grasping is the
primary demo.

## Safety

Safety is layered, and no single layer is trusted alone.

| Layer | What it enforces |
|---|---|
| **Physical kill switch** | An SPST switch wired inline with the EMS unit's positive output, independent of all software |
| **Brain refusals** | Sharp or hot objects, empty frames, non-grasp requests and unsupported motions produce no commands |
| **Intent gate** | No firing while the user is already closing their own fingers |
| **Confidence scaling** | Lower confidence shortens every stimulation |
| **Bridge limits** | `duration_ms` capped at 1,000 ms at the HTTP boundary, strict finger and action enums, a lock so two requests cannot interleave serial writes |
| **Priority stop** | `/stop` bypasses the serial command lock and returns while a timed pulse is in flight; the abort path sets an event first, then calls `/stop` |
| **Firmware caps** | Timed sequences are capped at 2,000 ms per finger, and a 5-second maximum-on watchdog turns everything off; long sequences abort on any incoming serial byte |
| **Operator hotkeys** | `ESC` in the overlay window and the calibration GUI's STOP ALL button |

> **Known gap: no serial-silence watchdog in the checked-in firmware.** The
> bridge and orchestrator documentation describe a 3-second serial watchdog
> that forces all relays off if the bridge goes silent. The checked-in
> [sinew_ems.ino](firmware/sinew_ems/sinew_ems.ino) implements only the
> 5-second maximum-on cap and the per-finger caps above. Until that is
> reconciled, rely on the kill switch and the 5-second cap, not on a
> disconnected host being detected.

Run **Verify Safety** in the calibration GUI before every session. It fires a
1,000 ms index pulse, sends `/stop` after 200 ms, requires `/stop` to return in
under 100 ms, and checks that no pulse is still in flight.

## Hardware

| Item | Description |
|---|---|
| EMS unit | Belifu dual-channel TENS/EMS device, Mode 15 |
| Relays | 3× 5 V single-channel, active-low, opto-isolated modules |
| Microcontroller | Arduino Uno or Micro |
| Edge computer | Raspberry Pi 4 or 5 |
| Webcam | Any UVC camera, 640×480 minimum |
| Electrodes | 3× 1×3 cm active pads and 1× 3×3 cm ground pad, cut from stock gel pads |
| Kill switch | SPST toggle, inline with the EMS positive output |

Relay pins in the checked-in firmware: **D2 = index, D3 = middle, D4 =
pinky**. The firmware reads newline-terminated commands at 115,200 baud
(`FINGER:INDEX:ON`, `ALL:OFF`, `PIANO:MARY`, and so on). The EMS intensity is
set by hand on the unit's dial; software never controls it.

## Quick start

### 1. Arduino

1. Open [firmware/sinew_ems/sinew_ems.ino](firmware/sinew_ems/sinew_ems.ino) in the Arduino IDE.
2. Select the board and port, then upload.
3. Open the serial monitor at 115200 baud. You should see `READY`.
4. Test: type `FINGER:INDEX:ON` and listen for a relay click, then `ALL:OFF`. With the bridge stopped, the firmware also releases the relay after its 5-second cap.

### 2. Hardware bridge (on the Pi, or any machine with the Arduino)

```sh
pip install -r requirements.txt
python hardware/receiver.py                 # listens on 127.0.0.1:5001
```

If auto-detection picks the wrong serial device, set `SINEW_SERIAL_PORT=/dev/ttyACM0`.
For the Pi webcam stream and boot-time services, use [pi/](pi/):

```sh
sudo apt update && sudo apt install -y python3-opencv
cd pi && pip3 install -r requirements.txt
python3 frame_server.py                     # camera frames on port 5002
bash install_systemd.sh                     # optional: auto-start on boot
```

### 3. Calibrate on a subject

```sh
pip install -r requirements-calibration.txt
SINEW_RECEIVER_URL=http://localhost:5001 python calibration/stim_gui.py
```

Start at the lowest intensity that produces any visible movement and raise
one step at a time. Record crosstalk and verified durations in
[hardware/calibration_log.md](hardware/calibration_log.md). Details are in
[hardware/README.md](hardware/README.md).

### 4. Run the demo

```sh
cp .env_empty .env          # set ANTHROPIC_API_KEY
python -m app.main
```

Edit [config.yaml](config.yaml) for the camera, bridge URL, wake phrase
(default `hey sinew`), Whisper model, abort window and confidence scale. Say
the wake phrase, then speak the intent, for example "grab the mug".

| Hotkey (overlay window) | Action |
|---|---|
| `SPACE` | Manual intent capture, skipping the wake phrase |
| `ESC` | Emergency stop, all relays off |
| `Q` | Quit |

Useful environment overrides: `SINEW_CAMERA_URL`, `SINEW_CAMERA_INDEX`,
`SINEW_WAKE_PHRASE`, `SINEW_WHISPER_MODEL`.

## Bridge API

| Route | Purpose |
|---|---|
| `GET /health` | Always 200, even if serial is down |
| `GET /status` | Serial state, last firmware ACK, watchdog countdown |
| `POST /stimulate` | `{"finger": "INDEX", "action": "ON", "duration_ms": 500}`; 400 on bad input, 503 on a serial drop |
| `POST /stop` | Emergency all-off, priority path |
| `POST /piano`, `/sign`, `/chord`, `/dance`, `/seq`, `/rapid`, `/stress` | Firmware modes |

## Testing

The tests run against a fake serial link and a mock bridge, so no hardware or
API key is needed except for the brain evaluation.

```sh
pip install -r requirements-dev.txt
python -m pytest tests
python tests/measure_stop_latency.py     # /stop latency while a pulse is in flight
python tests/mock_receiver.py            # stand-in bridge on port 5001
python tests/test_brain.py               # 8 cases against the real Claude API
```

Covered: orchestrator state transitions and abort, `/stop` bypassing the
command lock, concurrent `/stimulate` requests, voice level detection, and the
startup and shutdown path without a camera. The brain evaluation needs real
photographs in [tests/fixtures/](tests/fixtures/); the checked-in images are
placeholders, so its results are not meaningful until they are replaced.

## Repository layout

```
app/          orchestrator, brain, vision, voice, intent gate, state, overlay entry point
hardware/     Flask bridge to the Arduino, calibration log, hardware notes
firmware/     Arduino sketch (sinew_ems.ino)
calibration/  operator calibration GUI
prompts/      brain system prompt
pi/           Raspberry Pi receiver, frame server, systemd installer
laptop/       earlier laptop-side implementation, kept for reference
tests/        unit, integration and latency tests; fakes and fixtures
config.yaml   runtime configuration
```

## Limits

- **Prototype.** Built during a hackathon; no clinical testing, no
  characterization of stimulation parameters across users.
- **Three fingers only.** Index, middle and pinky; there is no thumb or ring
  finger channel, and no force or position feedback.
- **No closed loop.** The system does not sense whether the grasp worked.
- **Speech and vision depend on external services.** The brain calls the
  Claude API, and the default wake-phrase path runs Whisper locally.
- **Two code generations coexist.** `app/` and `hardware/` are current;
  `laptop/` and `pi/receiver.py` are earlier versions.

## Contributors

Built at StarkHacks 2026 by Revansh Phull,
[@SamanyuArora](https://github.com/SamanyuArora),
[@tirthpatel34](https://github.com/tirthpatel34),
[@AdhyotSingh](https://github.com/AdhyotSingh) and
[@L-Gupta](https://github.com/L-Gupta).
