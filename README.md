# ONEFIVE Jukebox

Stream Andrew's own music library from ONEFIVE to his phone over
Tailscale — no more copying every file to the phone by hand.

Built December 15, 2026, after Andrew pointed at the idea in the
Service Launcher brainstorm: his 5,000+ song library already lives on
ONEFIVE (the NUC's `/media/onefive` drive, shared to the Mac), and the
folder-to-Genre tagging done December 13 means the top folders are
meaningful shelves (Study Music, Purchased Songs, VGM, Workout…).

## How it works

- Glee Cast to GGP (v1.3.17, Jan 1, 2027): Andrew asked
  for all Glee Cast music in PVIII - S to move to GGP. A
  tag scan of both drives found exactly one such track,
  "Run the World (Girls)" (Glee: The Music, Volume 7),
  buried as "08 Track 08 1.m4a" under TRNSFR/heyboer;
  the 12-track Glee Christmas album already lives in
  Christmas Mix III and stayed. The track moved on both
  ONEFIVE and ONETB to GGPS III/GGP - Songz as
  "Glee Cast - Run the World (Girls).m4a", SHA-256
  verified identical, with a legacy-path id mapping so
  favorites/recent survive. PVIII - S 1380 -> 1379,
  GGPS III 205 -> 206.

- Fullscreen exit X mirrors Awake (v1.3.16, Jan 1, 2027):
  Andrew's screenshot showed the expanded player's dark 52px
  X overlapping the Smash cover, lower and bigger than Aero's
  Awake sun. The X is now the same 44px glass circle as Awake,
  on the same row, mirrored to the upper-left (40px at the
  landscape Awake spot when rotated).

- Never Say Never year + album (v1.3.15, Dec 31, 2026):
  The Fray's "Never Say Never" showed no year and album
  "Chillseeker" because the LimeWire rip is tagged with
  that album and no year. It is from their self-titled
  album (2009); it now displays that album and year
  wearing the self-titled sleeve as a curated cover.
  File untouched.

- Picture to Burn art + E.T. modest cover (v1.3.14,
  Dec 31, 2026): Taylor Swift's "Picture to Burn" showed
  no art and album "Not Found" -- the LimeWire rip's album
  tag is literally that. It now displays as track 2 of her
  self-titled debut (2006) wearing the debut sleeve. Katy
  Perry's "E.T." showed as "ET" by Unknown artist with no
  year (two untagged copies of the same recording) wearing
  the Teenage Dream sleeve, nude in cotton-candy clouds;
  Andrew asked for her whole body blurred. Both copies now
  display "E.T." by Katy Perry, Teenage Dream (2010),
  wearing a modest curated sleeve: loose oversized hoodie
  and sweatpants generated on (not tight), whole body
  blurred over the clothing, face/clouds/advisory sharp.
  Files untouched.

- Baby Girl year + cover (v1.3.13, Dec 31, 2026): Sugarland's
  "Baby Girl" showed no year and a generic "I'm A Single Mom"
  sleeve because the LimeWire rip is tagged album "Premium
  Quality Tunes" with no year. It is their debut single from
  Twice the Speed of Life (2004); it now displays that album
  and year wearing the real sleeve as a curated cover. File
  untouched.

- Heartbreaker art + label (v1.3.12, Dec 31, 2026):
  "Heartbreaker" by Jordin Sparks showed the missing-art
  placeholder, and at 1:21 Andrew wondered if it was a
  snippet. It is not a truncated studio song -- no studio
  release exists (no catalog match, not on any of her
  albums). It is her American Idol season 6 Top 16
  performance of Pat Benatar\u2019s "Heartbreaker" (Mar 7,
  2007) ripped from the broadcast, and 1:21 is the full
  TV-performance length, decaying naturally at the end.
  No other copy lives on ONEFIVE/ONETB. It now displays
  as "Heartbreaker (American Idol Live)" wearing her
  debut-album sleeve as a curated cover. File untouched.

- Ultra Dance 10 cover blur (v1.3.9, Dec 31, 2026): the
  embedded sleeve on "Live Your Life" (T.I. featuring
  Rihanna) is the Ultra Dance 10 cover, a woman in a bikini
  top. Andrew asked for her body blurred from the shoulders
  down with her face and the lettering left sharp. The
  blurred square lives in `covers/ultra-dance-10-blurred.jpg`
  as a curated art override keyed by exact filename, so it
  wins over the embedded sleeve in the list, Now Playing,
  and lock-screen art. Audio file untouched, as ever.

- All Your Life art (v1.3.8, Dec 31, 2026): "Love All Your
  Life" by The Band Perry showed the missing-art placeholder.
  That title is the lyric, not the song: the track is "All
  Your Life" (3:52, track 4 of the self-titled 2010 debut),
  and the root copy's wrong title tag plus empty album made
  exact artist+title art lookup unmatchable -- the miss was
  even negative-cached under the wrong name. The nested
  Heyboer copy of the same filename carries the right title
  (its embedded cover is a gradient placeholder; the real
  debut cover was already fetched for it), and the root
  copy's provenance comment names that Heyboer source. A
  display override now names the canonical title/album/year
  for both copies, which re-keys art lookup off the poisoned
  negative cache so the debut cover is fetched and served.
  Files untouched, as ever.

- Angels Among Us art + Angry Chair pair (v1.3.7, Dec 31,
  2026): the PVIII - S "Angels Among Us" nested under Randy
  Travis/Unknown Album showed the missing-art placeholder --
  it is Alabama mis-tagged (decoded audio bit-identical to
  the Christmas Mix III copy, same 262.87s), and the wrong
  artist poisoned every art lookup. A display override names
  Alabama, so it borrows the Christmas copy's embedded cover.
  The two Angry Chairs are not a duplicate either: 4:36 is
  the MTV Unplugged live recording, 4:48 the Greatest Hits
  studio cut, but both title tags read plain "Angry Chair";
  the live one now displays "Angry Chair (MTV Unplugged)".
  Files untouched, as ever.

- Toast never overlays the folder picker (v1.3.6, Dec 31,
  2026): the "Ready where you left off" pill painted across
  the open folder menu, hiding shelves. The toast is fixed at
  z-index 60 while the menu lives inside the sticky topbar's
  stacking context (z-index 20), so raising the menu alone
  cannot win. While the picker is open, toasts queue instead
  of showing, opening the picker tucks a showing toast away,
  and closing it re-shows the queued message. The next-load
  pill is suppressed the same way.

- Tap play actually plays (v1.3.5, Dec 31, 2026): after
  skipping forward twice Andrew got "Tap play to start" and
  tapping Play never worked. The document pointerdown
  resume handler fired before the button's click, flipped
  audio.paused to false, and togglePlay read the tap as a
  pause -- every tap self-cancelled. The resume handler now
  ignores the play button, togglePlay treats a rejected
  play / wedged element as play intent with a fresh reload,
  and blob pruning never revokes the URL in use.

- Duration regression, second case (v1.3.4, Dec 31, 2026):
  Yanking Out My Heart (Nickelback FLAC, real 3:36) showed
  2:19 with -1:17 remaining and restarted unprompted -- the
  same live-pipe under-report as This Is Love, caught before
  the v1.3.2 server half was restarted in. Verified against
  the fix: library/source/cache durations all 216.0/215.97s,
  a Range seek at the 2:19 mark returns exact cached bytes,
  and the test suite now executes knownDuration() in Node
  against both songs' numbers (40 of 200.5, 139 of 216)
  instead of only string-matching it. The v1.3.2/v1.3.3
  server restart landed Dec 31 late morning; the FLAC/WAV
  warm-up is running niced from there.
- Shuffle Previous means the song that actually played
  (v1.3.3, Dec 31, 2026): Previous used to play queuePos-1,
  whatever sat before the current song in the shelf list, so
  on shuffle going back landed on a different song than the
  one Andrew had just heard. A real play-history stack now
  records every track change; Previous pops it (lock screen,
  Watch, Maps remote and the in-page button all share it),
  Next after a Previous walks the forward stack back instead
  of rolling a new shuffle pick, and both stacks persist in
  localStorage and the NUC resume state so Previous survives
  iOS evicting the page. The >3s restart-first convention and
  the shelf-order fallback with no history are unchanged.

- Duration truth + stall recovery at the spot (v1.3.2, Dec 31,
  2026): This Is Love (Kutless FLAC, first play) showed 0:40
  instead of 3:20 and "Stream stalled — reconnecting"
  restarted it in the background. A first-play FLAC/WAV
  arrived as a live transcode pipe (no Content-Length, Range
  ignored); iOS reported the buffered-so-far length as the
  duration, the player/Media Session believed the element
  over the library, and stall recovery's currentTime clamp
  restarted from 0. Now: the library duration wins whenever
  the element under-reports by >10% (loop tracks excepted);
  stall recovery and scrubbing beyond the buffered end reload
  at the exact spot behind the resume-seek gate; the server
  waits for the transcode cache and answers mid-song Range
  requests exactly instead of piping from 0; FLAC/WAV join
  the niced background warm-up so first plays are seekable
  files; pipe streams finally leave a log line.
- Now Playing tap opens Jukebox (v1.3.1, Dec 31, 2026): iOS
  opened Chrome Remote Desktop from the lock-screen music
  card -- WebKit bug 267810, installed web apps without a
  manifest id resolve ambiguously and iOS picks another app.
  Manifest now carries bare id "onefive-jukebox" (path-form
  ids still failed on iOS), explicit scope, PWA start_url,
  Apple web-app metas. Andrew must delete and re-add the
  Home Screen Jukebox once: iOS reads the manifest only at
  install time. Aero/Launcher manifests got bare ids too.

- Header on the Awake line, no wasted gap (v1.3.0, Dec 31,
  2026): in Aero the app iframe already starts below the safe
  area, but iOS still reports the full safe-area inset inside
  the iframe, so the embedded header's safe-area + 28px top
  counted the notch twice and left a blank band with the
  title sitting well below the Awake sun. Embedded top
  padding is a plain 28px now -- title, song count, and sun
  share one 44px line, right reserve tightened to 64px (sun
  + 8px gap). Phone landscape matches the rail sun (top 6px,
  40px) with a 4px top / 60px right, and wider embedded
  windows keep the standalone 14px top. Standalone layout is
  unchanged.
- Mini-player art truth (v1.2.99, Dec 30, 2026): Creed
  With Arms Wide Open showed no art in the mini player --
  same gradient placeholder, plus the playback snapshot
  carried the reporting page stale art flag with no art_v
  cache-buster or year. The snapshot now overlays the
  server current public track, fetched covers in .art-cache
  count as art immediately in public_track, and their URL
  busts the old placeholder tile (art_v c2).
- Real covers, year, close button (v1.2.98, Dec 30, 2026):
  Andrew's PVIII - C screenshot showed gradient placeholder
  tiles instead of album art (Seventh Day Slumber, Nine
  Lashes). Those placeholders are embedded in the files
  (207 files / 71 covers on PVIII - C alone, 700x700 gradient
  with the album name), so they counted as art and enrichment
  never fetched the real cover. The generator JPEG fingerprint
  (700x700, JFIF 1.01, its quant tables) now marks them
  placeholder_art: never served, real cover borrowed/fetched
  into .art-cache, art_v busts the cached tile. Release year
  is read from date tags and shown right of the song title
  with a dot separator in the list and player. The fullscreen
  close X moved to the upper-left and stays visible. Pre-v8
  cache entries re-read in a background refresh pass so
  titles/art never blank while year/placeholder flags land.
- No more 99% stare (v1.2.97, Dec 28, 2026): tapping Alter
  Bridge's Down to My Last (FLAC, live 192k transcode pipe over
  cellular) reached 99%, then sat through the flat 20s stall
  watchdog plus a 4s retry pause before a Range resume fetched
  the final 626 bytes. The watchdog is adaptive now (12s with
  no bytes mid-load, 4s once 90%+ is in), a near-complete stall
  commits straight to streaming playback so the audio element
  Range-fetches the tail, in-app retries wait 1.5s, and the
  pill bar moves fractionally from real received bytes instead
  of integer steps.
- Folder re-click expands the queue (v1.2.96, Dec 28, 2026):
  the folder picker is a custom menu now (a native select
  never reports picking the same folder again). Clicking the
  folder you're already in clears the search and, if playback
  is looping a small search-result queue, expands that queue
  to the whole unfiltered folder/All Songs/Favorites -- the
  current song keeps playing and autoplay continues in the
  bigger scope. Switching to a different folder shows its
  unfiltered list but deliberately leaves the playing queue
  alone, so autoplay never jumps folders when a song ends;
  tapping a song is what re-scopes the queue.
- Seek before play on resume (v1.2.95, Dec 28, 2026): tapping
  play before the restored song's metadata arrived started it
  at 0:00, then cut to the resume spot. Restore now loads via
  a #t= media fragment and tryPlay is gated until the clock is
  verified at the resume timestamp -- no beginning audio.
  Search also autocapitalizes sentences now.
- Resume where you left off (v1.2.94, Dec 28, 2026): iOS evicts
  the Aero page after a few background minutes, closing every app
  in it. The song + exact timestamp (paused scrubs included) now
  persist on the NUC (.resume-state.json via /api/playback,
  served at /api/resume), not just page localStorage. Returning
  reloads that song at that timestamp, paused and ready -- never
  surprise autoplay. Newest of server/local copy wins.
- Shared playback state (v1.2.93, Dec 27, 2026): the playing page
  reports now-playing (track, position, queue) to /api/playback and
  executes remote commands posted to /api/playback/command, so the
  VanEk Maps mini-player mirrors this app instead of running its own
  random queue -- one song, one audio element, no double audio.
- Stable scrub (v1.2.92, Dec 27, 2026): scrubbing flashed the
  numbers fast back and forth around 9-10 minutes while barely
  moving. The slider had only 1,000 steps (one step ~2.8s on a
  47-minute track, so jitter flipped whole seconds), pointermove
  repainted the split/tooltip from the raw pointer while the label
  came from the quantized slider value, and there was no deadband.
  Now 10,000 steps, one stable target drives label/split/tooltip,
  the displayed second only changes after the position moves a
  deadband past it (1.5px of track touch / 0.75px mouse, min
  0.75s), the duration freezes at scrub start, and release commits
  exactly the displayed second. Arrow keys seek ±5s (Shift ±30s).

- Sticky header (v1.2.91, Dec 27, 2026): Andrew's screenshot
  showed songs awkwardly peeking out behind the scrolling
  🎧 Jukebox title while only the search row stayed pinned.
  The whole top block (title, song count, search, folder
  picker) is now one sticky bar with a solid background, so
  songs scroll under it cleanly. In the Aero phone shell the
  title row aligns with the Awake sun (safe-area + 28px, 44px
  row, 54px reserved on the right), and the stats are just the
  song count stacked between the title and the sun — the old
  centered subtext line (folder count, streamed-from) is gone.

- Stalled-connection honesty (v1.2.90, Dec 26, 2026): Andrew's
  YMCA Wi-Fi collapsed mid-load and everything ground to a halt
  with misleading labels. Four fixes: (1) tapping a song shows
  the loading pill immediately, before the queue fetch, and
  re-tapping the same song while its queue builds is ignored
  instead of spawning duplicate fetches; a failed queue fetch
  now says so instead of looking dead. (2) A manual tap aborts
  the next-track prefetch download so it stops competing for
  bandwidth (the upcoming claim stays, so auto-advance still
  lands on the same track). (3) A stall while Andrew is in the
  app says "Connection stalled — retrying" and retries in
  4s; "Paused, resumes on return" is reserved for actually
  backgrounded/offline. (4) Search keeps previous results on
  screen with a Searching note, aborts superseded requests,
  times out at 10s, and turns Load more into an exact Retry
  instead of hanging over an empty-looking library.

- Loading pill never outlives playback (v1.2.89, Dec 26, 2026):
  Andrew left the app mid-download and came back to the 47-minute
  Project M track playing with the pill frozen at 52%. Two holes:
  a track that starts playing by another path (auto-advance /
  resume) now cancels its own background download, and a fetch
  iOS froze in the background (not paused, just never settling)
  restarts from the exact byte via Range on return instead of
  sitting frozen. The buffering pill also hides the moment sound
  is actually playing, even if the 'playing' event was missed.

- Hover scrub preview (v1.2.87, Dec 24, 2026; refined v1.2.88):
  with a mouse/pen, hovering the timeline floats only the
  timestamp at the cursor (no +/- delta) with a ghost marker on
  the track; clicking seeks exactly there via the existing
  preview-then-commit flow. Touch gets no tooltip -- finger
  scrubbing still previews in the elapsed label. The track
  itself splits at the hover/hold/drag point (the playhead when
  idle): left of the point is the default pink, right of it is
  the same pink grayed out, repainting live as the point moves.

- Mac Pixel Buds resume (v1.2.86, Dec 24, 2026): Buds out / tab
  left alone, then no auto-resume. Explicit pauses are stamped so
  a system pause (Buds removed, route change, Safari reclaim)
  keeps play intent and resumes on visibility/focus/Buds
  reconnect (devicechange) -- never retried while hidden, so it
  cannot blast the speakers. The pending-play watchdog no longer
  gives up after 6 retries. Playback state (track, queue,
  position, intent) persists in localStorage, so a Safari tab
  discard/reload restores mid-song; Buds play or first tap
  resumes if autoplay is rejected.

- No iOS text inflation (v1.2.85, Dec 23, 2026): Safari randomly
  autosized Jukebox text about 1.6x while layout boxes stayed
  normal size. text-size-adjust is pinned to 100% (as the Service
  Launcher already had) and song/now-playing titles carry explicit
  16px sizes, so Dynamic Type / per-site text size cannot blow up
  the fixed-size player UI.
- Resumable giant-track loads (v1.2.84, Dec 23, 2026): a tapped
  song whose download stalls 20s (47-min Project M on gym Wi-Fi)
  no longer fails and throws the bytes away. The load pauses with
  its percent kept, auto-retries in 15s while the app is open, and
  resumes from the exact byte via HTTP Range when Andrew returns
  to the app or comes back online, then plays at 100%.
- Portrait play button + first-song percent (v1.2.77, Dec 17,
  2026): fullscreen controls were wider than a phone, so flexbox
  squeezed the play button into a tall oval; controls no longer
  flex-shrink and fullscreen sizes scale with viewport width,
  keeping the button a true circle. Starting a song from nothing
  playing now shows the loading pill with the real buffered
  percent (buffered end / duration, capped 99) until playback
  actually starts -- streaming stays synchronous for iOS autoplay.
  Expanded player hides the launcher Awake/X overlay and swaps
  in its own exit X in the same spot; tapping it returns to the
  normal list view instead of closing the service.
- One truthful loader (v1.2.76, Dec 17, 2026): opening via Service Launcher showed two percentages (launcher overlay, then library loader). Embedded, Jukebox hides its own overlay and reports real boot stages (10/55/90, ready at library on screen) to the launcher's single overlay; direct open uses same stages, no random ease.
- Files are served **in place** from
  `/media/onefive/00. All Music Playlists Revamped LOCAL` — nothing is
  copied, moved, or modified. Quarantine folders (broken MP3s and
  duplicate originals) are excluded.
- HTTP Range streaming, so iOS Safari can seek and resume.
- Tag metadata (title/artist/album/duration/cover art) is read with
  mutagen in a background indexer and cached in `.index-cache.json`.
  A full tag scan on exFAT takes minutes, so the library is browsable
  by filename/folder immediately and enriches as indexing progresses;
  the header shows honest indexing progress.
- Playlist-stamped shelves (v1.1.0): some folders were tagged as
  compilations — artist tag holds a playlist label ("Christmas Mix",
  "Workout Mix"), one generic cover image was stamped over the real
  album art, but the true artist survived in the album-artist tag and
  the album tag stayed correct (46 of 47 Christmas tracks, found
  December 15, 2026). The files are never rewritten. For those tracks
  the jukebox displays the album-artist and fetches the real cover art
  by exact artist+album lookup (iTunes Search), cached in
  `.art-cache/`; no confident match means the embedded art shows as
  before. Ordinary tracks are untouched, including Various Artists
  compilations where the artist tag is the performer.
- Missing album art (v1.2.0): 1,827 of 5,233 tracks had no embedded
  cover (found December 15, 2026, mostly the Z10 and VGM shelves).
  The jukebox fills them in the background without touching the files:
  first by borrowing the embedded cover of a sibling track with the
  same artist+album, then by exact artist+album (or artist+title)
  lookup on iTunes Search, cached in `.art-cache/` with 30-day
  negative caching (lookup errors such as an iTunes 403
  rate-limit are never negative-cached; the pass stops and the
  next restart retries). No confident match keeps the placeholder — a
  wrong cover is worse than none. The header shows filling progress.
- WMA/Opus/Ogg files (which iOS Safari cannot play) are transcoded to
  MP3 on the fly with ffmpeg. Those tracks cannot seek; everything
  else (MP3/M4A/FLAC/WAV) streams natively.
- Phone-first UI: search, folder shelves, shuffle-all, favorites and
  recently-played (localStorage), fullscreen player, repeat modes, and
  Media Session metadata/handlers so lock-screen controls work.
  Installable to the Home Screen (standalone manifest) for background
  playback outside the Service Launcher viewer.
- Study Music shelf (v1.2.2): 380 tracks carried the playlist label
  "StudyMusic3" as artist and album, so the generic-label resolver
  now recognizes it (and "NonStudyMusicAI") and displays the real
  album-artist (George Winston, James Horner, Suno AI for the AI
  duplicates, and so on); the label album is dropped so artwork
  lookup keys by song. Two pre-Suno rips stamped album-artist
  "Suno AI" despite rip-era "Original genre:" comments are not
  credited to AI: "Highway Blues" shows its composer, Tony Crombie.
  AcoustID had left this shelf hint-consistent-unconfirmed, which
  is why the label survived; files remain untouched.
- Favicon / install icon (v1.2.1): purple-to-pink headphones and a
  music note on the UI's dark background (`public/favicon.svg`,
  with ICO, apple-touch, and 192/512 PNG fallbacks wired into the
  page head and the manifest, which previously declared no icons).
- Load more (v1.2.3): the button hides once every match is shown.
- Unknown artist (v1.2.4): tracks with no artist tag say so instead of showing the folder name as if it were the artist (the Heyboer 2_0 shelf audit, Dec 15, 2026).
- Grandparents shelf (v1.2.5): 121 of 180 GGP tracks carried
  artist "GaGP" and one flag cover, with no album-artist to
  resolve from; display artist now resolves from a curated
  album map (Bookends = Simon & Garfunkel, Greatest Hits split
  Doors/Doobie Brothers by title, etc.) and real cover art is
  fetched by exact lookup. Files untouched.
  Its `display:block` rule had been overriding the `hidden`
  attribute, so a two-result search still offered "Load more (2 of 2)"
  (spotted December 15, 2026).
- iOS background playback (v1.2.6): a song could stop while the
  lock screen still showed it playing (reported Dec 15, 2026).
  Two causes fixed: advancing to the next track awaited a metadata
  fetch after 'ended', which loses iOS's background media grant —
  the next track is now fetched and preloaded while the current
  one plays, so the advance is synchronous; and a mid-song stall
  (buffer underrun / Tailscale drop) had no recovery — a watchdog
  now reconnects at the same position (up to 3 tries per track),
  mid-song errors recover instead of skipping, Media Session
  playback/position state is kept truthful, and playback resumes
  on return to the page if iOS paused it unasked. Explicit pauses
  (button, lock screen) are never overridden.
- Folder dropdown (v1.2.7): the top Shuffle button and the
  horizontally-scrolling folder chips became one dropdown beside
  search — All songs and Favorites first, then every folder
  alphabetized with its track count (Andrew, Dec 15, 2026: the
  chips made shelves hard to find). Shuffle remains in the player
  controls, and pressing play with nothing picked still shuffles.
- Centered header (v1.2.7): the ONEFIVE Jukebox title and the
  songs/folders stats line under it are centered (Andrew's ask,
  Dec 15, 2026).
- Compact header (v1.2.8): the title is just "🎧 Jukebox" and shares
  the Service Launcher Awake/X line on the left (safe-area + 10px,
  52px tall, right ~218px reserved for the floating controls), with
  the songs/folders stats centered underneath. Fixes the title
  hiding under the Awake pill and gives the song list the reclaimed
  row (Andrew, Dec 15, 2026).
- Control feedback (v1.2.9): toasts (Shuffle On/Off, Repeat, and the
  new quick "Next Song" / "Previous Song" confirmations on manual
  skips) fade and rise in, then fade and settle out over .45s each
  way instead of blinking; rapid presses swap the text and restart
  the timer in place. An active shuffle (and repeat, same toggle
  pattern) wears the play button's purple-pink gradient, and every
  player control shows that gradient under the finger while pressed
  (JS pointer/touch `.pressed`, since iOS `:active` is unreliable),
  clearing on release (Andrew, Dec 15, 2026).
- iOS background playback round 2 (v1.2.10): Andrew's Maps/watch
  test (Dec 15, 2026) showed the current song keeps playing in the
  background but advancing to the next one silently failed, and
  watch play gave no sound until the page was foregrounded. Round 1
  had preloaded the next track into a second audio element that was
  never played, then discarded that buffer and pointed the main
  element at a fresh network URL on 'ended' — a load iOS will not
  start for a backgrounded page. Now there is exactly one audio
  element (the one that earned the tap gesture): the next song's
  bytes are fetched into a blob while the current song plays
  (started immediately in playTrack, re-kicked on hide; 48 MB cap,
  network fallback above it; ~3 blobs kept, rest revoked), and
  'ended' synchronously sets that blob URL on the same element and
  plays. A play() iOS still rejects keeps the intent and retries
  via the watchdog / on return instead of giving up, lock-screen
  and watch handlers cover play/pause/stop/next/previous/seek
  (previous/next use cached metadata so they are synchronous too),
  and a blob iOS refuses to decode retries once over the network.
  Andrew's locked-phone/Maps/watch retest is the real proof.
- Stamp leak + alphabetical lists (v1.2.11, sort polish v1.2.12): Andrew's PVII-S
  screenshots (Dec 15, 2026) showed the Study eagle cover and
  artist "NonStudyMusicNotAI" on six PVII tracks -- that stamp
  variant was not recognized outside the Study shelf. It (and
  spaced variants) now resolves like the other playlist labels:
  real artist from album-artist (Alice = The Buffalo Touch, Run
  Through the Jungle = CCR), the FLAC `albumartist` tag (Kutless),
  or curated overrides identified by exact title + duration
  (Beach Boys = LOCASH, Your Time Is Gonna Come = Led Zeppelin;
  You Really Got Me matches no known version, so Unknown artist).
  Stamped embedded art is never served outside the Study shelf --
  placeholder until real art is borrowed/fetched -- and a playlist
  label is never displayed as an artist. Two mis-identified Led
  Zeppelin tags fixed display-side: "01 Black Dog.mp3" (4:55)
  was labelled "The Train Kept A Rollin'" / The Last Concert
  (Andrew heard Black Dog), and "03 You Shook Me.mp3" was
  labelled "Nobody's Fault but Mine" / Mothership. Artwork
  matching gained a relaxed second pass (edition/feat./remaster
  dressing, comma/& artist joins) after the exact pass, stamped
  tracks may borrow a sibling's real cover, and old negative-cache
  misses retry once under the improved matcher. Files untouched.
- Alphabetical everywhere (v1.2.11): song lists were in file-path
  order (01 Alice, 01 Apple, 01 Beer, 01 Black Dog...), so titles
  only looked alphabetical until a filename disagreed, and
  Favorites were in heart-tap order. All songs, every folder,
  search results, the playback queue, and Favorites are now
  persistently A-Z by visible title on every Load-more page
  ("The ..." files under T, where it is seen; numbers natural).
- Search autoplay (v1.2.13): Andrew asked why playback did not
  continue through the search results like Spotify (Dec 15, 2026).
  The queue now snapshots the exact list that was tapped (each row
  carries its search/folder/Favorites context; stale list loads are
  discarded), so a search-box debounce race cannot shrink it to the
  one tapped song. A search queue plays through its results in A-Z
  order and wraps to the top instead of stopping at the last
  result; a one-result search queues more by the same artist (or
  the same shelf) behind it, fetched while still foreground so
  background advance keeps working. Folder / All / Favorites queues
  still stop at the end unless Repeat All, and shuffle still
  shuffles within whichever list is queued. The player shows the
  queue source and position ("Queue: Search ... · 3 of 14").
- Search apostrophes + sticky search row (v1.2.14): Andrew
  searched "You\u2019re" for MercyMe's "You're to Blame" and it
  never appeared (Dec 15, 2026) -- iOS smart punctuation types a
  curly apostrophe, the tag carries a straight one, and the
  filename is "You_re To Blame". Search now folds curly/straight
  apostrophes, missing apostrophes, and underscores between
  letters into one key on both sides (you're = you\u2019re =
  youre = you_re), and the search input opts out of autocorrect.
  The same screenshot showed the search box and folder dropdown
  scrolled up underneath the launcher's floating Awake/X pills;
  the search row is now sticky, pinned just below that line when
  embedded, with a solid background.
- Snowman eagle art (v1.2.15): Andrew's screenshot (Dec 15, 2026)
  showed "The Snowman's Music Box Dance" (George Winston, Study
  shelf) still wearing the stamped eagle cover. Its album tag was
  stamped away and the song-title lookup can never match -- iTunes
  titles the three Snowman pieces 'Three Pieces from "the
  Snowman": ...', and "01 Tramarack Pines" misspells Tamarack --
  so those four Forest tracks kept the eagle while their siblings
  got the real Forest cover by exact title. Curated display
  overrides now name the album (Forest, tracks 1/10/11/12), which
  re-keys art lookup to artist+album; one fetched cover serves all
  four. Files untouched.
- Search placeholder + clear on shelf change (v1.2.16): the
  search box placeholder is just "Search" (Andrew, Dec 15, 2026),
  and picking a folder/Favorites/All in the dropdown clears any
  typed search instead of filtering the new shelf by the leftover
  query; a pending debounced search is cancelled so it cannot
  stomp the dropdown choice.
- Study eagle sweep (v1.2.17): Andrew opened the Study shelf
  (Dec 15, 2026) to a wall of stamped eagle covers -- the old rule
  suppressed stamped art everywhere except Study, on the theory it
  was at least that shelf's own cover. Audit: 319 Study tracks were
  serving the eagle (219 Suno AI, 64 andrewdabeast25, 31 unknown,
  5 real-artist), while 48 generic Study tracks already had real
  fetched covers. Suppression is now by image hash: the two
  stamped covers (eagle, grandparents flag) are never served
  anywhere, Study included, with a hash check in the art endpoint
  as belt-and-braces; genuine embedded covers on generic-labelled
  tracks (Beans and Brainwaves, Refill My Focus, four Non Study
  Suno tracks) keep showing and may donate borrowed art. Generic
  tracks re-read tags once (index cache v4) so the stamp is
  recognised. Two James Horner eagle tracks are Back to Titanic
  tracks 3/10, so overrides name that album, and the relaxed art
  matcher now strips parenthetical album subtitles ("Back to
  Titanic (More Music from the Motion Picture)"); negative-cache
  misses retry once under it. The rest show the honest placeholder
  until real art matches. Files untouched.
- VGM shelf rename (v1.2.18): "VGM Not Full & EDM" became
  "VGM NF & EDM" (Andrew, Dec 15, 2026) so the folder dropdown
  entry and its song count fit on one line. Track ids hash the
  old folder name for that shelf, so Favorites, recent, and the
  index cache survive the rename.
- PVIII rename (v1.2.19): after Dads Other CDs merged into the
  Purchased shelves (Dec 15, 2026), Andrew renamed PVII - C /
  PVII - S to PVIII - C / PVIII - S. Track ids hash the old
  folder names for those shelves (same legacy-name mapping as
  the VGM rename), so Favorites, recent, and the index cache
  survive; curated display overrides were re-keyed to the new
  folder names, so Black Dog stays Black Dog. Files untouched.
- Watch previous/next controls (v1.2.20): Andrew's Watch showed
  only play/pause flanked by -10s/+10s, no previous/next (Dec 15,
  2026). iOS prefers the +-10s seek pair over the track pair in
  compact controls (Watch, lock screen, Dynamic Island) when both
  are registered, and can ignore handlers bound before the element
  becomes Now Playing. The seek pair is now explicitly cleared
  (scrubber seekto stays) and Media Session binding re-runs on
  every 'playing' event, so the Watch gets previous/next.
- Typo-tolerant search (v1.2.21): Andrew searched "torrero"
  (Dec 15, 2026) and got "Nothing matches" -- Goose's song is
  "Torero", one r, copied over from Apple Music that evening.
  Exact search is unchanged; only when it finds nothing does a
  second pass forgive typos (doubled letters squeezed, edit
  distance 1, or 2 for long words, transpositions count once;
  short words never fuzz), and the page labels the results
  "No exact match -- showing close matches."
- No wake-lock or fullscreen controls of its own — the Service
  Launcher's master Awake toggle covers it, per fleet convention.

Tailnet-only: NUC OpenRC service `onefive-jukebox`, local
127.0.0.1:8116, Tailscale Serve :8475. Never Funnel-exposed — this is
Andrew's personal library, for Andrew's devices only.

- Transcode cache (v1.2.22): Opus/Ogg/WMA tracks (iOS cannot play
  them natively) are transcoded once to cached MP3 files in
  `.transcode-cache/`, warmed in the background at startup, and
  served with HTTP Range like native files. The old live ffmpeg
  pipe had no Content-Length, so iOS showed duration "-:--", could
  not seek, and stall recovery restarted the song from 0 screen-off
  (Hyrule Circuit, Dec 16, 2026). The player also falls back to the
  library-known duration, treats a premature ended as a recoverable
  stall, and the stall watchdog no longer false-fires when iOS
  throttles timers while the clock still advances.
- One-result search loops (v1.2.23): a search with a single result
  used to expand into same-artist/shelf autoplay, so "crisp"
  (Crisp Climb Castle) handed off to an unrelated Smash track
  (Andrew, Dec 16, 2026). His rule: the search queue is the search
  results, wrapping -- A B C A B C, and at length 1 that means the
  one song repeats ad infinitum. The expansion is removed,
  queueWraps() allows a one-song search queue (shuffle included),
  the track is its own prefetched upcoming so the screen-off blob
  handoff restarts it, and the queue line reads
  'Queue: Search "crisp" \u00b7 looping \u00b7 1 of 1'.
- Search relevance ranking (v1.2.24): search results rank by
  closeness to what was typed instead of alphabetically, so
  "project m" puts the Project M tracks on top instead of
  burying them under Project 86 songs that only matched
  "project" plus a stray letter "m" (Andrew, Dec 16, 2026).
  The typed phrase in title/artist beats scattered words, whole
  words beat prefixes beat substrings, one-letter words count
  only as whole words, title outweighs artist/album/filename/
  folder, and A-Z breaks ties. Typo-pass results rank by where
  the near-miss landed. Static lists (All songs, folders,
  Favorites) stay alphabetical, and the search queue follows
  the displayed ranked order.
- Scrub time preview (v1.2.25): dragging the seek bar now shows
  the target time in the elapsed label as you scrub, and the seek
  commits on release. The old handler set currentTime without
  touching the label while timeupdate kept rewriting the thumb
  from the old clock, so scrubbing from 15:44 to 13:22 still read
  15:44 (Andrew, Dec 16, 2026). While scrubbing, timeupdate no
  longer stomps the preview; a cancelled drag restores the real
  position, and the live-pipe guard (no seek without a finite
  element duration) is unchanged.
- Next-song loading percent (v1.2.26): tapping a song now loads
  it in the background with a visible percent pill (real bytes
  over Content-Length, capped at 99 until done) while the current
  song keeps playing untouched. At 100% the pill disappears and
  playback switches over to the downloaded blob. A newer tap,
  Next/Previous, or pause supersedes a pending load; a failed
  load keeps the current song playing and says so; the current
  song ending mid-load waits for the tapped song instead of
  auto-advancing past it (Andrew, Dec 16, 2026).
- Loading percent + pointer cursor (v1.2.27): the percent now
  lives in its own never-truncated span beside the loading
  title -- it used to sit at the end of the one-line label, so
  a long title ellipsized it off the pill entirely (Andrew's
  Mac screenshot, Dec 16, 2026). Song rows also show the
  pointing-hand cursor on desktop (rows are divs, so the
  button cursor rule never reached them), with a hover wash
  on devices that hover.
- Favorites empty message (v1.2.28): the empty-list message now
  matches why the list is empty. Picking Favorites clears the
  search box, so the old hard-coded "Nothing matches. Try a
  different search or folder." read as a failed search when the
  real reason was no favorites on that device yet (favorites
  live in each browser's localStorage, so the Mac list can be
  empty while the phone's hearts are fine). Favorites now says
  so and how to add one; search, folder, and empty-library
  cases each get their own honest line, and a stale message no
  longer flashes while the next list loads (Andrew, Dec 16,
  2026).
- Canonical shelf renames (v1.2.29): Andrew dropped the
  sort-forcing prefixes so the shelves file alphabetically in
  the dropdown (Dec 16, 2026): "00. Study Music XII.VIII" ->
  "Study Music XII.VIII", "01. Non Study Music - AI" ->
  "Non Study Music - AI", "Z. Christmas Mix III" ->
  "Christmas Mix III", and "Z2. GGP - Songz (1)" -> "GGPS III"
  (Good Grandparents Songs, version III). The loose Cellofourte
  "Awake and Alive" (Skillet tribute) moved from Loose files
  into PVIII - C, where a near-identical copy already lived;
  both kept. Track ids hash the old folder names (and the old
  loose path), so Favorites, recent, and the index cache
  survive; Study display overrides re-keyed to the new name.
- Zextra Misc (v1.2.30): with "Awake and Alive" filed into
  PVIII - C, the 24-hour white-noise track was the only file
  left at the library root, so Andrew renamed its virtual
  shelf from "Loose files" to "Zextra Misc" (Dec 16, 2026) --
  a fun sort-forcing name that files it at the bottom of the
  A-Z folder dropdown instead of mid-list. Display name only:
  the file stays at the root and its track id (hashed from the
  root path) is unchanged, so favorites/recent survive.
- Logo home (v1.2.31): on large screens (desktop/tablet) the
  whole headphones + Jukebox title is clickable (Andrew,
  Dec 16, 2026): it clears the search field and brings the
  list back to All songs, dropdown included, while the
  current song and its queue keep playing untouched. Phones
  keep the plain, non-clickable title.
- Logo home on mobile + All Songs (v1.2.32): Andrew extended
  the title tap to phones too (Dec 16, 2026) -- the v1.2.31
  large-screen gate is gone, so tapping/clicking the
  headphones + Jukebox title on any viewport clears the
  search and returns to All Songs (now spelled with a capital
  S in the dropdown, queue line, tooltip, and aria label),
  current song and queue untouched.
- Unique AI covers (v1.2.33): Andrew's AI songs all wore the same
  generic cover -- audited Dec 16, 2026, 413 of 419 tracks on
  Non Study Music - AI embed one identical image, all 532 Study
  Music Suno Sessions tracks embed one other, and 283 more Suno
  tracks on the Study shelf carried only the stamped eagle
  playlist cover, which is suppressed. Each of those
  1,228 songs now gets a uniquely generated cover drawn from its
  title (Andrew's example: "5G" big inside the art for
  5G Everywhere): a keyword motif where the title suggests one
  (coffee cup, moon, waves, signal arcs, book...), otherwise a
  seeded equalizer, with the title in big type, a take badge for
  (v4)/(1) markers, and a palette seeded per track so alternate
  takes differ. Presentation-side SVG, files never rewritten;
  the six AI tracks with genuine one-off embedded covers keep
  them (generation only replaces the two known shared covers,
  hash-matched, or missing art). A cached PNG rendering serves
  Media Session lock-screen artwork, which does not reliably
  accept SVG, and an art_v cache-buster makes the new covers
  show immediately instead of after the day-long art cache.
- Sunrise/sunset theme (v1.2.34): light between sunrise and
  sunset, dark between sunset and sunrise (Andrew, Dec 16,
  2026) -- the sun decides, not the phone's appearance
  setting. The Jukebox was dark-only before; it now has a
  light palette on CSS variables, and a small script in the
  page head computes Hudsonville, MI sunrise/sunset in-page
  (NOAA solar equations, no network, no location prompt),
  sets the theme before first paint, and re-checks every
  minute and on tab return so an open page flips itself at
  sunrise/sunset. The browser chrome color follows too.
- AI covers, Study shelf (v1.2.35): the 283 Study-shelf Suno
  tracks turned out to carry the stamped eagle cover rather
  than no cover, so the first generated-cover pass skipped
  them; stamped-art AI tracks now count as coverless for
  generation, verified live by art_v counts per shelf
  (Andrew, Dec 16, 2026).
- AI cover variants (v1.2.36): keyword palettes now have three
  seeded variants each, so duplicate titles / alternate takes
  (the two "America's Fire" tracks) no longer come out
  visually identical; art_v bumped so browsers pick the new
  drawings up immediately (Andrew, Dec 16, 2026).
- Wonder OST dedupe (v1.2.37): the 5-hour Super Mario Bros.
  Wonder soundtrack existed twice -- the MP3 in VGM - Full
  displaying as "OST 2" by "Super Mario Wonder" (filename
  parse), and a duplicate Opus misfiled in PVIII - S. Same
  recording verified by waveform correlation; the Opus stray
  was removed and a display override names the canonical MP3
  "Super Mario Bros. Wonder OST" by Nintendo, like its
  shelf siblings. Cache entries predating a curated override
  now re-read automatically (Andrew, Dec 16, 2026).
- Wonder cover art (v1.2.38): Andrew supplied the Super
  Mario Bros. Wonder box art himself (Dec 16, 2026); the
  5-hour OST had no embedded cover and no fetchable match.
  A cropped square lives in `covers/` and is served
  presentation-side at the normal art URL, keyed by
  filename so it survives shelf moves and title fixes
  (the curated-override plumbing rode in with v1.2.37).
  The audio file is untouched.
- Go Vacation cover art (v1.2.44): Andrew supplied the Go
  Vacation box art himself (Dec 16, 2026) while AGY was
  still merging the OST playlist into one file, so no
  Go Vacation track was in the library yet. The cropped
  square lives in `covers/go-vacation.jpg` and is
  pattern-matched (filename/title/album) presentation-
  side, so the cover applies automatically when the
  merged OST is shelved, whatever it is named. Audio
  files are untouched.
- VGM cover art (v1.2.39): the VGM shelves had no album art at
  all -- all 419 tracks on VGM - Full / VGM NF & EDM showed the
  generic music-note placeholder, Project M included (Andrew,
  Dec 16, 2026). iTunes exact matching can never fix these
  (slot-code artists, empty albums, Nintendo soundtracks mostly
  absent), so VGM tracks now map by game/franchise from folder,
  subpath, title, and filename to that game's box art, fetched
  from Wikipedia's summary API and cached presentation-side in
  .art-cache/vgm-<game>.jpg; files never rewritten. The whole
  Project M / Brawl OST folder shares the Project M title-screen
  art Andrew pointed at (seeded into the cache; Wikipedia logo
  is the refetch fallback). Deca Sports has no Wikipedia cover,
  so it wears the Wii Sports sleeve rather than the placeholder,
  and the Lensko EDM singles fetch their real iTunes single
  covers by cleaned title.
- Compilation sleeves + same-song double-click (v1.2.40):
  Skillet "Hero" wore a Promo Only compilation cover and
  Matchbox Twenty "3 A.M." wore a KISA volume cover (Andrew,
  Dec 16, 2026) -- and the generic pass was wider: 119 tracks
  sat in known various-artist compilation series (Promo Only,
  KISA, NOW, WOW/Bravo hits, Radio 538 Hitzone, samplers and
  friends). Those sleeves are never served now; real art is
  fetched by exact artist+title, the compilation name no
  longer displays as the song's album, and Hero / 3 A.M. name
  their canonical albums (Awake / Yourself or Someone Like
  You) presentation-side, files untouched. An artist's own
  Greatest Hits and soundtrack covers stay. The duplicate
  "01 Hero (1).m4a" (identical decoded audio) was removed
  with a backup kept outside the library. Clicking the song
  that is already loading/starting is now ignored instead of
  cancelling and restarting it a couple of seconds in; once
  it has loaded, clicking it again restarts it as before.
- Wii Sports Resort cover (v1.2.41): Andrew supplied a Wuhu
  Island image for the Wii Sports Resort OST (Dec 16, 2026),
  whose embedded cover was the audio-joiner logo and whose tags
  read "Mix by audio-joiner.com" with the composer repeated
  dozens of times. The image joins the curated covers/ map
  (center-cropped square, presentation-side, file untouched)
  and wins over the fetched Wikipedia sleeve; a display
  override names the track properly, and the curated art_v
  bump makes browsers show it immediately.
- Galaxy 2 cover art (v1.2.42): Andrew supplied the Super
  Mario Galaxy 2 art himself (Dec 16, 2026); the 2.2-hour
  OST in VGM - Full had no embedded cover. A cropped square
  lives in covers/ and is served presentation-side at the
  normal art URL, keyed by filename. The audio file is
  untouched.
- Galaxy cover art (v1.2.43): Andrew supplied the Super
  Mario Galaxy art himself (Dec 16, 2026); the 2.2-hour OST
  in VGM - Full had no embedded cover, only the fetched
  Wikipedia sleeve. His cropped square in covers/ wins over
  the fetched art, presentation-side, file untouched.
- Wipeout cover art (v1.2.45): Andrew supplied the ABC
  Wipeout: The Game box art himself (Dec 16, 2026) -- a
  perfect square, as he noted. It joins the curated covers/
  map keyed by filename and wins over the fetched Wikipedia
  sleeve, which is the 1995 futuristic racer: a different
  Wipeout entirely. Presentation-side; the audio file is
  untouched.
- VGM art fetch fix (v1.2.46): keep Wikimedia thumbnail size
  as served; rewriting to 600px drew HTTP 400 for some covers.
- NSMBW cover + Odyssey pair (v1.2.48): Andrew supplied the
  New Super Mario Bros. Wii art himself (Dec 16, 2026,
  already square); it joins the curated covers/ map keyed by
  exact filename and wins over the fetched Wikipedia sleeve,
  without dressing Newer Super Mario Bros. Wii in it. The
  two Super Mario Odyssey OST files in VGM - Full (tagged
  320 kbps 4h10m with embedded art, and an untagged ~255
  kbps 4h07m "OST 2" rip with none) now differentiate by
  display title -- the second reads "Super Mario Odyssey OST
  (OST 2)" by Nintendo instead of a song called "OST 2" --
  and both map to the Odyssey game cover. Files untouched.
- Switch Sports cover art (v1.2.49): Andrew supplied the
  Nintendo Switch Sports box art himself (Dec 16, 2026,
  already square); it joins the curated covers/ map keyed by
  filename and wins over the fetched VGM sleeve for the
  1h15m OST in VGM - Full. Presentation-side; the audio
  file is untouched.
- Compilation sampler catch (v1.2.47): three more sleeves the
  first pass missed -- "Now Best - That's What I Call
  Music!", a Concrete Approved sampler, and a Fall Out Boy
  album sampler -- now count as compilation art too, for
  118 compilation-sleeve tracks remaining after the Hero
  duplicate removal (Andrew, Dec 16, 2026).
- Wii Sports title theme + cover (v1.2.50): the lone original
  Wii Sports track ("R16 - Wii Sports - Title Theme") sat in
  the Brawl/Project M disk-project subfolder wearing Project M
  art and tagged to that album. At Andrew's word (Dec 16, 2026)
  it moved up into VGM NF & EDM proper -- a single track, not a
  full OST -- with its track id preserved via the legacy-path
  map so favorites survive. Andrew supplied the Wii Sports box
  art himself (a perfect square); it joins the curated covers/
  map keyed by filename, a display override names the album
  Wii Sports, and a pattern (Wii Sports, not Resort/Switch
  Sports) stages the same cover for the full OST AGY is merging,
  whatever that file ends up named. Audio file untouched.
- VGM art fetch fix (v1.2.51): Lensko title split also cuts
  on the fullwidth separator, so Let's Go refetches its cover.
- Brawl cover + pair (v1.2.52): Andrew supplied the Super
  Smash Bros. Brawl box art himself (Dec 16, 2026, already
  square). It joins the curated covers/ map keyed to the two
  giant VGM - Full OST files only, so the individual
  Brawl/Project M disk-project tracks keep their own art and
  Project M stays Project M. The pair are different
  recordings -- his 99% instrumental cut (7h20m) and the
  full 100% singing original (8h18m) -- so display titles
  now name that difference instead of listing one title
  twice, with the album reading Super Smash Bros. Brawl.
  Presentation-side; audio files untouched.

- Mario Kart 8 Deluxe cover art (v1.2.53): Andrew supplied the
  box art himself (Dec 16, 2026); cropped square (case spine
  and top strip trimmed) into the curated covers/ map,
  pattern-keyed on Mario Kart 8 so the merged OST in VGM - Full
  and the single MK8 tracks in VGM NF & EDM (Hyrule Circuit,
  N64 Rainbow Road) all wear it, and any Deluxe OST shelved
  later does too. Mario Kart 7 / Wii do not match.
  Presentation-side; audio files untouched.

- Smash Ultimate cover art (v1.2.54): Andrew supplied the
  key art himself (Dec 16, 2026); center-cropped square into
  the curated covers/ map, keyed by exact filename to the
  giant VGM - Full OST and the Ashley's Song single. Not
  pattern-keyed: Brawl disk-project tracks mention Ultimate
  in their album tag and keep their own art.
  Presentation-side; audio files untouched.

- NSMBU Deluxe cover art (v1.2.55): Andrew supplied the
  New Super Mario Bros. U Deluxe box art himself (Dec 16,
  2026, near-square); center-cropped square into the curated
  covers/ map, keyed by exact filename to the giant VGM -
  Full OST, beating the fetched VGM sleeve without dressing
  New Super Mario Bros. 2 / Wii in it.
  Presentation-side; audio file untouched.

- Mario Kart Wii cover art (v1.2.56): Andrew supplied the
  Mario Kart Wii box art himself (Dec 16, 2026); cropped
  square into the curated covers/ map keyed by exact
  filename, winning over the fetched Wikipedia sleeve for
  the VGM - Full OST. Mario Kart 7 / 8 tracks keep their
  own art. Presentation-side; the audio file is untouched.

- FlingSmash cover art (v1.2.57): Andrew supplied the
  FlingSmash box art himself (Dec 16, 2026, already square);
  resized into the curated covers/ map keyed by exact
  filename, winning over the fetched VGM sleeve for the
  VGM - Full OST. Presentation-side; audio file untouched.

- Punch-Out!! cover art (v1.2.58): Andrew supplied the Wii
  Punch-Out!! box art himself (Dec 16, 2026, near-square;
  center-cropped) while AGY was still merging the 60-track
  OST playlist into one file, so it is pattern-keyed in the
  curated covers/ map and applies automatically when the
  merged OST is shelved, whatever it is named.
  Presentation-side; audio files untouched.

- Super Mario Odyssey cover art (v1.2.59): Andrew supplied
  the box art himself (Dec 16, 2026, near-square);
  center-cropped square into the curated covers/ map, keyed
  by exact filename to both giant VGM - Full OST recordings.
  They wear the same cover while their display titles keep
  the two different rips distinguishable, beating the tagged
  copy's embedded art and the fetched VGM sleeve.
  Presentation-side; audio files untouched.

- Breath of the Wild cover art (v1.2.60): Andrew supplied
  the box art himself (Dec 16, 2026, already square) while
  AGY was still merging the 123-track OST playlist into one
  file, so it is pattern-keyed in the curated covers/ map
  and applies automatically when the merged OST is shelved,
  whatever it is named. Tears of the Kingdom keeps its own
  cover. Presentation-side; audio files untouched.

- Tears of the Kingdom cover art (v1.2.61): Andrew supplied
  the box art himself (Dec 16, 2026, already square) while
  AGY was still merging the OST playlist into one file, so
  it is pattern-keyed in the curated covers/ map and applies
  automatically when the merged OST is shelved, whatever it
  is named. Breath of the Wild keeps its own cover.
  Presentation-side; audio files untouched.

- Bowser's Fury cover art (v1.2.62): Andrew supplied the
  box art himself (Dec 16, 2026, near-square; center-cropped
  square into the curated covers/ map). Pattern-keyed so the
  giant VGM - Full OST and the individual Bowser's Fury
  singles in VGM NF & EDM all wear it, beating the fetched
  VGM sleeve; Giga Bowser and Bowser's Castle keep their own
  art. Presentation-side; audio files untouched.

- Super Mario 3D World cover art (v1.2.63): Andrew supplied
  the box art himself (Dec 16, 2026); center-cropped square
  into the curated covers/ map, keyed by exact filename to
  the giant VGM - Full OST, beating the fetched VGM sleeve.
  Bowser's Fury singles keep their own cover even though
  their album tag also says 3D World. Presentation-side;
  audio file untouched.

- Mario Kart 7 cover art (v1.2.64): Andrew supplied the
  box art himself (Dec 16, 2026, already square; resized
  into the curated covers/ map). Pattern-keyed so the
  giant VGM - Full OST and the Rainbow Road single in
  VGM NF & EDM both wear it, beating the fetched VGM
  sleeve; Mario Kart 8 and Mario Kart Wii keep their own
  covers. Presentation-side; audio files untouched.

- Nintendo mixes cover art (v1.2.65): the four "Nintendo
  music for/to..." mood mixes in VGM - Full all wore one
  identical fetched sleeve, so Andrew picked something fun
  (Dec 16, 2026) -- swim-trunks Mario, Tiara, and a Power
  Moon from Odyssey, center-cropped square into the curated
  covers/ map, keyed by exact filename to the four mixes
  only. Wii Music Collection and the Float Away mixes keep
  their own sleeves. Presentation-side; audio files
  untouched.

- Sonic the Hedgehog 2 cover art (v1.2.66): Andrew supplied
  the title-screen art himself (Dec 16, 2026); center-cropped
  square into the curated covers/ map, keyed by exact filename
  to the giant VGM - Full OST, beating the fetched VGM sleeve.
  The Sonic Adventure / CD / Heroes singles keep their own art.
  Presentation-side; audio file untouched.

- Five AGY-merged giant OSTs shelved (v1.2.67): Breath of
  the Wild (123/134 tracks, 4h44m), Tears of the Kingdom
  (210/215, 10h39m), Go Vacation (63/63, 2h42m), Wii Sports
  (50/50, 34m), and Punch-Out!! (60/60, 1h52m FLAC) landed
  in VGM - Full wearing Andrew-supplied box art. The merged
  files carry no tags, so display overrides name them like
  their VGM - Full siblings. The Zelda pair is missing its
  Nintendo-blocked tracks (11 / 5, listed in
  missing_tracks.txt); Smash Ultimate stayed unmerged in
  Downloads at 346/381 pending its bot-gated 35, per
  Andrew's call not to merge an incomplete cut.

- AppleDouble sidecars are not tracks (v1.2.68): copying the
  Go Vacation OST in over SMB left a macOS "._" sidecar that
  scanned as a phantom track with no duration. The scanner
  now skips dotfiles and dot-directories outright.

- Breath of the Wild OST completed (v1.2.69): Andrew supplied
  a single complete 6h23m file (Dec 16, 2026), replacing the
  123/134-track AGY merge that had been pulled from the shelf
  for its 11 Nintendo-blocked tracks. The WebM container was
  remuxed losslessly to Opus under the same filename, so the
  display override and Andrew-supplied box art apply as
  before; the incomplete copy and the Mac originals were
  deleted after SHA-256 verification. Tears of the Kingdom
  remains pulled pending its 5 blocked tracks.

- Smash Ultimate OST shelved complete (v1.2.70): AGY merged
  all 381 tracks (26h40m, 1.2 GB Opus) after the bot-gated
  final 35 were retried, and copied the single file into
  VGM - Full over Tailscale SMB (Dec 16, 2026). A display
  override names it like its VGM - Full siblings and
  Andrew's supplied key art covers it by exact filename --
  still not pattern-keyed, so Brawl disk-project tracks
  tagged "Ultimate Expanded Soundtrack" keep their own
  art. The incomplete Tears of the Kingdom merge was
  deleted the same afternoon pending a complete
  re-download; Breath of the Wild is already complete.

- Tears of the Kingdom OST shelved complete (v1.2.71): AGY
  re-downloaded the playlist and merged all 215 tracks
  (11h02m, 665 MiB Opus), copying the single file into
  VGM - Full over SMB (Dec 16, 2026) under the filename
  its display override and Andrew-supplied box art already
  keyed on, so it shelved with correct title and cover and
  no code change. All six giant OSTs are now complete.
  The transcode cache builder's flat 30-minute timeout --
  which killed the 26h40m Smash build before it could
  land -- now scales with track duration, and cache
  warming runs smallest-first so one giant OST cannot
  block the rest.

- Stream cache-busting + Bowser's Fury loudness (v1.2.72):
  Andrew live-tested Crisp Climb Castle still quiet after its
  boost to -16 LUFS and Mount Magmeow 25-50% under MercyMe's
  "3:42 A.M." (Dec 16, 2026). The reference measures -6.85
  LUFS integrated (true peak +1.54 dB -- a loudness-war
  master), ~9 dB over both tracks, and the bare-id stream URL
  let the browser's hour-long cache and the session blob cache
  serve pre-boost Crisp bytes. Both tracks were re-encoded
  from their originals with gain + limiter to about -9.9 LUFS
  (true peak under -0.6 dB, no clipping), and stream URLs /
  blob keys now carry size+mtime so an in-place file replace
  is heard immediately.

- All queues wrap (v1.2.73): folder, All Songs, and Favorites
  queues now cycle back to the top at the end like search queues
  already did (Andrew, Dec 16, 2026, after Christmas Mix III
  stopped at Wizards in Winter, 66 of 66, instead of returning
  to Silent Night). Wrapping is unconditional -- Repeat Off and
  Repeat All both wrap, Repeat One still loops the single track,
  shuffle still picks a random next track, and manual
  Next/Previous wrap via playAt's modulo. prepareUpcoming
  preloads track 0 while the last track plays, so the wrap is
  seamless screen-off.

- Spacebar + media keys (v1.2.74): spacebar toggles play/pause
  on the page body (never while typing in search or on a focused
  button, which keeps its native space-click). Media Session
  metadata is now claimed before play() with app-icon artwork
  fallback and handlers re-bound on every play/pause transition,
  so macOS routes Pixel Buds / media keys to the Jukebox tab
  instead of opening Apple Music (Andrew, Dec 16, 2026).
  The Sleep control was replaced by a fullscreen / full-tab
  player button: album art pops big, controls move up and grow
  (clutch on mobile), same player element so nothing restarts;
  native Fullscreen API where available, CSS overlay on iPhone.
