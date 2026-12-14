# Shafata

Shafata is an AI character for a TikTok live. It sits in a drawn room, listens to the host's voice, answers comments, reacts to gifts and follows, and changes its face, mood and voice as the live goes on.

The app is Python and three web pages. No framework, no build step, no database.

## What it does

- Reads the live chat through TikTokLive: joins, comments, gifts, follows, likes, shares, guests.
- Answers with an LLM (any OpenAI-compatible endpoint), or with a local set of canned replies when there is no key or the API is down.
- Keeps a mood that drifts with time and events, and a closeness score for each viewer.
- Speaks with edge-tts, changing rate and pitch with the emotion and the shape it is in.
- Draws itself and its room as SVG in the overlay page, and moves its mouth with the real audio level.

The model answers in one line of tags:

```
[FORM:cat][LANG:ar-EG][ACT:idle][EMO:happy] the reply text
```

Six shapes: `normal, pizza, cat, robot, balloon, teapot`. Thirteen emotions. The tags drive the drawing, the voice and the language.

## Run it

Python 3.10 or newer.

```bash
cd shafata
pip install -r requirements.txt

python shafata.py --demo   # no keys, no audio: runs a short scripted live and exits
python shafata.py --test   # type events by hand in the terminal
python shafata.py          # a real live
```

`--demo` pushes a fixed list of events through the whole pipeline with the local brain and writes to `data_demo/`. Add `--wait N` to delay the start.

`--test` gives you a prompt where you type events:

```
Chat | sara | hello
Gift | karim | Rose x5
Join | mido |
heard: يا شفاطة إزيك
idle
mood
sleep
wake
form:cat
emo:happy
```

A real live needs two things in `config.json`: `tiktok_username` and an API key. The key can also come from the environment:

```bash
export SHAFATA_API_KEY=...
```

`config.json` also holds `base_url` and `model`, so Gemini, OpenAI, OpenRouter or a local Ollama all work as long as the endpoint speaks the OpenAI chat format.

## Pages

| Page | URL | Where it goes |
| --- | --- | --- |
| Overlay | `http://127.0.0.1:8765` | OBS browser source, 1080x1920, "Control audio via OBS" on |
| Control | `http://127.0.0.1:8765/control` | Any browser |
| Ears | `http://127.0.0.1:8765/ears` | Chrome or Edge, not OBS |

The overlay is the scene: the room, the character, the comment bubbles, the effects.

The control page is the dashboard: live stats, mood meters, force an emotion for 8 seconds, put it to sleep or wake it, change the shape, push a test event, make it say something, change voice and hearing settings, and see the closest viewers and the last events.

The ears page is the microphone. Open it in Chrome or Edge, press the mic button, allow the microphone. Say the wake word ("يا شفاطة") and then talk normally for 25 seconds after the last reply. Three modes: wake word only, everything you say, or off. Headphones help, otherwise the mic hears its own voice; there is an echo filter but it is not perfect.

## Settings

| Key | What it does |
| --- | --- |
| `tiktok_username` | The live account, with the `@` |
| `base_url`, `model`, `api_key` | The LLM endpoint. Leave `api_key` empty to use `SHAFATA_API_KEY` |
| `host`, `port` | Default `127.0.0.1:8765` |
| `idle_seconds` | Silence before it starts talking on its own |
| `hear_mode` | `wake`, `always`, `off` |
| `wake_words` | Words that start a conversation with the host |
| `host_name` | What it calls the host |
| `expressive_voice` | Change rate and pitch with the emotion |
| `allow_sleep`, `sleep_after` | Let it fall asleep after N seconds of quiet |
| `room_time` | `auto`, `day`, `sunset`, `night` |
| `echo_guard` | Ignore speech that sounds like its own last reply |
| `reconnect_delay` | Seconds between TikTok reconnects |

Mood, bonds and memories live in `data/` (`data_demo/` and `data_test/` in those modes). A viewer typing "انساني" wipes their record.

## What is not there yet

- No images. The character and the room are drawn as SVG inside `overlay.html`. `assets/` holds only a note about the optional replacement files (`room.jpg`, `normal.png`, `normal_talk.png`, and one per shape). If you add them they replace the drawing, but the face expressions only exist in the drawn version.
- No tests. There is no test suite, only the demo and test modes.
- No license file yet.
- The local fallback brain is a fixed set of lines, not a small model. It keeps the character talking, it does not think.
- Speech recognition is the browser's own, so it only works in Chrome and Edge, and the audio may go to Google or Microsoft servers depending on the browser. edge-tts is an online service too.
- TikTokLive is an unofficial library. It breaks when TikTok changes something on their side.
- The server listens on `127.0.0.1` and rejects POST requests from other origins. That is on purpose. If you put it behind a proxy, keep it on localhost.

## Docker

```bash
cd shafata
docker build -t shafata .
docker run -p 127.0.0.1:8765:8765 shafata
```

The image runs `--demo` by default. Inside the container it has to listen on all interfaces, so the Dockerfile sets `SHAFATA_HOST=0.0.0.0`; the port publish above is still bound to `127.0.0.1` only.

## The word list

`shafata/blocked.txt` is one word or phrase per line. Any event or reply that contains one is dropped. It is a rough filter, not moderation, and it is deliberately short.

The Arabic README is in [README.ar.md](README.ar.md).
