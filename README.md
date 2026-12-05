<p align="center"><img src="docs/icon.png" width="128" alt="JamFrame icon"></p>
<h1 align="center">JamFrame</h1>
<p align="center">Your TV's art mode, showing the record that's playing.</p>

When music plays in a room, the TV in that room shows the album cover as a muted, matted print, like the rest
of the art on the wall. When the music stops, the TV goes back to what it was showing.

It follows Sonos speakers or a Control4 system, puts the picture on a Samsung Frame, a Google TV or anything
with a browser, and runs on any always-on computer in the house.

![A cover as JamFrame shows it: faded, on a paper mat](docs/example.jpg)

![JamFrame on a TV: a cover goes up when music starts, waves move with the song, covers change with each song across the Aurora, Pop art, Kaleidoscope, Snow and Print styles, the screen dims at night, and a wall of what played shows when the music stops (made-up covers)](docs/demo.webp)

## What it does

**The picture**

- **Covers as prints.** Less colour and contrast, a warm cast, a mat tinted by the cover, a soft shadow and
  paper grain. Mat in paper, white, charcoal, or the cover's own colour.
- **A caption like a gallery label.** Song, artist and album under the cover; optionally the playlist or radio
  channel, and a heart on songs you've liked.
- **Six styles, or Auto.** Print (above); Blur, the cover blown up and blurred behind itself as CarPlay does;
  Aurora, the cover's colours as light moving across a dark screen; Pop art, rows of the cover screen-printed in
  loud inks; Kaleidoscope, the cover turning in mirrored slices; Snow, a dark blur with snow drifting down behind
  the cover. **Auto** picks one for each cover from its brightness, colour and detail: Dark Side of the Moon
  gets Blur, Abbey Road a Print, the Velvet Underground's banana Pop art. A Samsung Frame gets a still of each.
- **Animated changes.** Develop (a darkroom print coming up), Dissolve, Ink bleed, Sleeve (the cover slides out
  of the mat) and Fade. Rotate through them, shuffle, or pin one.
- **Lyrics**, in four styles: large and faint either side of the cover, a column in the margin, one line, or
  typed out as it's sung.
- **Sound waves off the cover**, in five styles, coloured by the cover's own edges and moving at the song's
  tempo. In Grooves the mat becomes a record that spins up as a song starts and winds down as it stops.
- **A wall of what was played** when the music stops: the covers of the last few hours in slowly sliding rows,
  for a few minutes before the screen goes back to what it was doing.
- **A clock and the weather** for when nothing is playing, in four faces; or keep the last cover up with the
  time in a corner; or go dark.

**The music**

- **Each room on its own.** Music in one room changes that room's screen only; rooms sharing a stream show the
  same cover, and change to the next one at the same moment. A room with a screen can also show the music of
  a neighbour that has none.
- **Sonos, Control4 or HomePod**, whichever plays your music. All at once is fine.
- **Any source**: Spotify, AirPlay from a phone, SiriusXM and other radio (the song's cover rather than the
  channel logo, with the channel in a corner).
- **Records, by ear.** A turntable carries no song information, so JamFrame listens to a few seconds of the
  room and has the song named.
- **More with Spotify connected**: lyrics that land on the line, the next song as this one ends, and skip,
  pause and like from the settings page.

**The house**

- **A settings page for your phone, tablet or laptop**, with a live preview of each room. Anything can be set
  for one room only. It doubles as a remote: play, pause and skip a Sonos room, and change its style.
- **Says when something is wrong.** Each room's row tells where its music is coming from, when its TV last
  checked in, and the last error.
- **Stays out of the way.** Never takes a screen from someone watching TV, ignores the TV's own sound, keeps
  quiet hours, and can wake a sleeping Frame only if you allow it. At night it dims, warms the picture, calms
  the waves and shrinks the words.
- **Sized for the TV it's on.** Tell it each TV's size and a print is as big in real inches on the 85-inch as
  on the 65-inch.

## How it works

```
 Sonos / Control4  ──▶  watch.py, on an always-on computer  ──▶  the screen in that room
   what's playing        picks the cover, serves the screens        shows it
```

`watch.py` asks each room what it is playing every few seconds. For each room it serves a full-screen page at
`http://<this-computer>:8765/?room=<room name>` that draws the mat, cover, caption, lyrics and waves, and
animates when the music changes. Any browser can show it.

For art TVs it instead makes a finished 4K still of the print and has the TV display it in its own art mode,
then puts back what was there when the music stops.

## Quick start

```sh
git clone https://github.com/Potato-Poke/jamframe.git && cd jamframe
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
python3 -m venv .venv-records && .venv-records/bin/pip install -r requirements-records.txt   # only for records
.venv/bin/python watch.py
```

Open `http://localhost:8765/settings`, go to **Home & accounts → Rooms**, add a room using its name exactly as
Sonos (or Control4) has it, and play something. The preview at the top is that room's screen.

On a Mac, `scripts/install-mac.sh` makes it permanent: a login service keeps the watcher running, and
`~/Applications/JamFrame.app` starts it if needed and opens the settings page. If go2rtc (the doorbell camera's
relay) is in `~/jamframe-tools/go2rtc` (`bin/go2rtc` and `go2rtc.yaml`; set `GO2RTC_DIR` for elsewhere), it gets
the same login service, restarted if it stops, and the app starts it too. `scripts/install-mac.sh remove` undoes all of it.

## Screens

| Screen | How the picture gets there | Shows | Status |
|---|---|---|---|
| Anything with a browser | Open the room's page full screen | Everything, animated | Works |
| Samsung Frame | Its own art mode, over the home network. Nothing to install | A still: print and caption | Works, on a 2020 Frame |
| Google TV (TCL, Hisense, …) | The **JamFrame TV app** (`tv/`), which opens the room's page when music starts | Everything, animated | Works, on a Hisense CanvasTV |
| TCL art TV | [BetterFrame](https://github.com/spinogrizz/betterframe), a replacement art mode | A still: print and caption | Written; not yet run on a TV |

Stills follow the same settings as the animated page: style, fading, mat, cover size, grain, caption and TV size.
What is left to prove on real TVs is in [docs/when-the-85QM6K-arrives.md](docs/when-the-85QM6K-arrives.md).

### Samsung Frame

In **Rooms**, choose "Samsung Frame" for the room and enter the TV's address. The first time, the TV may ask
you to allow "JamFrame": accept with the remote.

- JamFrame only acts while the Frame is **showing art**. A Frame that is being watched is left alone.
- The picture goes into "My Photos" with no Samsung mat (the mat is in the picture) and is deleted when the
  music stops or changes. The art that was up before is put back.
- A change takes about nine seconds: the picture has to be uploaded. With the caption on, that is every song;
  with it off, only when the album changes.
- Samsung's own brightness, motion sensor and sleep keep working, since the TV never leaves its art mode.
- **Wake the TV** (Settings → Screen & idle → TV size): music wakes a Frame that is asleep, by wake-on-LAN, and
  switches it to its art. JamFrame must have seen the TV awake once, to learn its hardware address, and the TV
  needs "Power On with Mobile" enabled. Older Frames leave the network when asleep. Afterwards the TV is left
  on its art; its own sensor and timer turn it off. Not yet confirmed on a real TV.
- **Switch to art** (same place, per room): when music starts and the Frame is on an input (a Control4 or
  cable box, say), switch it to its art. Once per run of music: switch back and it is yours until the music
  stops. JamFrame cannot tell which input is showing, so turn this on only for a TV that mostly shows music.

Samsung has changed this interface between model years. A 2019 Frame (QN65LS03R) works too, including switching
from an input to art. Confirmed on a 2020 Frame (QN75LS03T): the print fills
the screen with no extra mat, the change does not flash, and brightness matches the TV's other art.

### Google TV

`scripts/install-tv.sh <TV address> "<room name>"` builds the app and installs it over the TV's debugging
connection (Settings → System → About → press "Android TV OS build" seven times, then Developer options → USB
debugging). The app shows the room's page when music starts, only if the TV is asleep, on its screensaver or
on its home screen, and stays away if you dismiss it. When the music is over (after the wait and the wall of
covers) the watcher tells the app, and the screen closes, however it was opened. Tried on a Hisense CanvasTV
(Android 12).

The watcher announces itself on the home network, so if the computer's address changes the app finds it again
by itself within half a minute.

**Without a computer (Sonos only, new).** `scripts/install-tv.sh <TV address> "<Sonos room>" "" alone` sets the
app to follow that room's Sonos speaker itself: it finds the speaker on the network, reads what it plays, and
serves the page from inside the TV, taking the room's look from the watcher once at install. Covers, caption,
waves and lyrics work; the wall, weather, Spotify's extras and other sources need the watcher. Tried on the
Hisense: it opened for a song, closed after it, and woke the TV from sleep.

### A tablet (Fully Kiosk)

A wall tablet can show a room's page as its screensaver: in [Fully Kiosk](https://www.fully-kiosk.com),
Settings → Screensaver, set **Screensaver Wallpaper URL** to `http://<this-computer>:8765/?room=<room name>`,
leave the playlist empty, set the screensaver brightness to full and pick a timer. The tablet shows the song
while it sits idle; a tap brings back the app beneath, and the cover returns when it goes idle again. Not yet
tried on a real tablet.

### TCL art TV

`scripts/install-betterframe.sh` installs BetterFrame, unmodified, from its own repository. It needs `adb`, the
Android SDK and a JDK. BetterFrame was tried by its author on the A400 Pro only.

## What can play

| Source | Cover | Song and artist | Position | Extras |
|---|---|---|---|---|
| Spotify on Sonos | From Sonos | Yes | To the second; exact with Spotify connected | Up next, playlist, liked |
| Spotify through Control4 | From Control4 | Yes | Exact with Spotify connected | Up next, without Spotify's help |
| AirPlay from a phone | From the phone | Yes | Yes | Spotify's extras too, when it is Spotify being AirPlayed |
| SiriusXM on Sonos | The song's cover | Yes | From the start of each song | Channel logo and name in a corner |
| SiriusXM over AirPlay | From the phone | Yes | Counted by JamFrame | Channel name in a corner |
| Other radio | The song's cover if found, else the station's logo | When the station sends them | Counted by JamFrame | Station logo and name |
| A record, through Control4 | Found once the song is named | By listening | From where the needle is | "Turntable" as the source |
| A HomePod (Siri, Apple Music, AirPlay) | Spotify's own when it is Spotify, else found by name from the right album | Yes | Yes | Spotify's extras too, when it is Spotify |
| The TV's own sound | Never shown | | | |

**SiriusXM.** From the Sonos app, Sonos passes along the song, artist, album, channel and a small cover.
JamFrame shows the song's cover, not the channel's logo: a sharp one found by name when it is from the album
SiriusXM names, otherwise the one SiriusXM sent. During talk and adverts the channel's logo is the picture.
From the SiriusXM app over AirPlay, the song arrives as "Artist - Song" with the show as the artist and the
channel as the album; JamFrame unpacks that. No logo comes over AirPlay, so the corner shows the name alone.

**A missing cover** (some AirPlay and radio) is looked up by the song's name.

**HomePods.** A room follows the HomePod of its name: a room called "Office" follows "Office", or "Office (2)"
as Apple names a second device in a room. Nothing to pair or sign in to. Only HomePods count, so an Apple TV of
the same name is left alone, and a room's Sonos or Control4 music comes first.

## Control4 (optional)

For homes where Control4 plays the music. A JamFrame room named like a Control4 room follows it: song, artist,
album, cover, length and next track come from the controller.

In **Settings → Home & accounts → Control4**, enter the account's email and password and the controller's
address. Control4 gives a pass that lasts a day and wants the password to renew it, so both are kept in
`control4.json` on your computer, readable only by you and never sent to a page.

Confirmed on a Core 1 with Triad One amplifiers and Spotify Connect.

### Records

Sources listed under **Name by ear** (by default, one called "Turntable") have no song of their own, so they
are recognised by sound. JamFrame joins the room's audio stream on the Control4 network for nine seconds,
fingerprints what it hears on your computer, and puts the fingerprint to Shazam. It listens when a record
starts, when the song should be over, and once a minute in between, so a new record shows within about a
minute; never continuously. It keeps the last song up through a quiet
passage. Cover, caption, lyric timing and tempo all follow.

- A record is only on the network **while a second room is playing it too**. Played in its own room alone, the
  sound never leaves that room's amplifier.
- Shazam is reached through the open-source [shazamio](https://github.com/shazamio/ShazamIO) library, not a
  service Shazam offers to other programs. It may stop working without notice. It needs an older library than
  the HomePod support does, so it has an environment of its own, `.venv-records`; `scripts/install-mac.sh`
  makes it.
- Joining Control4's audio is undocumented, and doing it wrongly interrupts playback. How it works, and what
  to avoid, is in [docs/control4-audio-notes.md](docs/control4-audio-notes.md).

## Spotify (optional)

Sonos reports where a song is to the second and nothing about what comes next. A connected Spotify account
fills that in. Sign-in is Spotify's own (authorization code with PKCE): JamFrame never sees your password, and
what Spotify hands back stays in `spotify.json` on your computer, readable only by you.

1. At [developer.spotify.com](https://developer.spotify.com/dashboard) create an app. Tick **Web API**, and give
   it the redirect address shown on the settings page: `http://127.0.0.1:8765/spotify/callback`.
2. Paste the app's Client ID into **Settings → Home & accounts → Spotify**.
3. On the computer JamFrame runs on, press **Connect Spotify** and approve.

The controls need Spotify Premium. A room uses Spotify's details only while Spotify is playing the same song
the room is. Playlists Spotify generates itself (Daily Mix and the like) cannot be named.

## Settings

Everything is adjusted at `http://<this-computer>:8765/settings`. On a phone the preview stays pinned at the top
with the tabs under it; on a wider screen it sits in a sidebar with the settings in columns beside it. Changes
save as you make them and reach the screens within a few seconds.

Pick a room at the top and anything you change applies to that room only: the bedroom can be dimmer and
slower than the living room.

| Tab | Section | Controls |
|---|---|---|
| Remote | | Play, pause, skip and style for the room picked, when it has a Sonos speaker |
| Style & caption | Style | Auto, Print, Blur, Aurora, Pop art, Kaleidoscope, Snow |
| | Print | Fading, cover size, mat, paper grain |
| | Caption | On or off; song, artist, album, playlist or channel, a heart if liked; position; size; radio station badge; up next |
| Motion & lyrics | Cover change | Style, length, and **Play it now** to try one |
| | Lyrics | Off, Backdrop, Margin, Line, Typewriter |
| | Sound waves | Off, Ripples, Grooves, Pressed, Rays, Strings; strength; colour from the cover's edges or one ink |
| Screen & idle | TV size | The TV's size in inches; wake the TV; switch to art; same real size on every TV |
| | Screen | Brightness, night mode (dimmer, warmer, calmer, smaller words), burn-in shift |
| | When the music stops | How long to wait; a wall of the covers played, for up to ten minutes; then black, the last cover with the time in a corner, or a clock in one of four faces |
| | Quiet hours | Hours in which nothing is shown |
| Home & accounts | Rooms | Room name, its art TV's kind and address, other rooms whose music it also shows; what each is playing, from where, and when its TV last checked in |
| | Control4, Spotify | Connect, disconnect; which Control4 sources are named by ear; playback buttons |
| | Weather | On or off, place, °F or °C |
| | Never show | Line-in and radio stations |
| | PIN | Optional, for changing settings |

Settings live in `settings.json` beside the code; the page is the easier way to edit it.

## What leaves your network

Nothing, unless you switch one of these on:

| Feature | Goes to | What is sent |
|---|---|---|
| Lyrics | [LRCLIB](https://lrclib.net) | Song, artist and album names |
| Sound waves' tempo; a missing or sharper cover | [Deezer](https://developers.deezer.com/api) | Song, artist and album names |
| Weather | [Open-Meteo](https://open-meteo.com) | The place name you typed, then its coordinates |
| Spotify | Spotify | Your sign-in, on Spotify's own site; then requests about your playback, and the cover of a Spotify song a HomePod plays |
| Control4 | Control4 | Your account sign-in, once a day |
| Records by ear | Shazam | A fingerprint of nine seconds of sound, not the sound |

Tempo is measured on your computer from Deezer's 30-second preview when Deezer lists none; that needs
`afconvert` (on every Mac) or `ffmpeg`. It is the song's speed, not the position of each beat.

## In the box

| File | Does |
|---|---|
| `watch.py` | Follows the rooms and drives their screens |
| `display.py` | Serves the room pages and the settings page; holds every setting and its limits |
| `display/index.html` | A room's screen: mat, cover, caption, lyrics, waves, clock |
| `display/settings.html` | The settings page |
| `treat.py` | Cover in, finished 4K print out: `python treat.py cover.jpg out.jpg` |
| `spotify.py` | The Spotify link |
| `control4.py` | The Control4 link |
| `c4audio.py` | Listens to a Control4 room's audio over the network |
| `recognise.py` | Names a song from a few seconds of sound |
| `homepod.py` | What the HomePods are playing |
| `tempo.py` | A song's tempo: `python tempo.py "Artist" "Song"` |
| `check.py` | Checks the lot against stand-ins for every device and service: `python check.py` |
| `tv/` | The JamFrame TV app for Google TVs |
| `scripts/` | Installers for the Mac, the TV app and BetterFrame; the TV app's build; the icon's drawing |
| `docs/` | What is left to prove on real TVs; notes on Control4's audio |

Try the screens without any of it: `python display.py one.jpg two.jpg` cycles through your own pictures.

## Good to know

- The computer running `watch.py` has to stay awake, and on the same network as the speakers and TVs.
- Give that computer and each TV a fixed address in your router, so the addresses in the settings stay right.
- The settings page has no password unless you set a PIN. The PIN is a courtesy lock for a home network: it
  travels unencrypted and is stored in `settings.json`.
- `settings.json`, `spotify.json`, `control4.json` and the TV app's signing key are yours and stay out of git.

## Thanks

[SoCo](https://github.com/SoCo/SoCo) for talking to Sonos,
[samsung-tv-ws-api](https://github.com/xchwarze/samsung-tv-ws-api) for talking to the Frame,
[BetterFrame](https://github.com/spinogrizz/betterframe) for the TCL art mode,
[pyControl4](https://github.com/lawtancool/pyControl4) for showing how Control4 signs in,
[shazamio](https://github.com/shazamio/ShazamIO) for naming songs,
[LRCLIB](https://lrclib.net) for the lyrics, [Deezer](https://developers.deezer.com/api) for tempos and covers,
and [Open-Meteo](https://open-meteo.com) for the weather.

## License

[MIT](LICENSE): use it, change it, share it. BetterFrame is a separate project with its own terms; none of its
code is in this repository.
