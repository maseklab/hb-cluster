# Changelog
All notable changes to HB Cluster (HB Manager and HB Workers) are documented in this file. The format is based on Keep a Changelog and the project uses Semantic Versioning.

## [2.16.0] - Unreleased
### Added
- **Prepare tab (beta):** pick films, folders or Blu-ray and DVD discs (folders or ISO) in Inputs and the Manager lists what they contain – titles, audio and subtitle tracks, HDR, average bitrate – using the same HandBrake scan as the HandBrake GUI, so title numbers, chapters and crop match. The picker shows folder sizes and what a folder holds (a disc deeper inside, ISO, MKV, REMUX, a series with its seasons and episodes) and greys out samples; results are cached across restarts and sources already in the queue or history are marked. Dolby Vision shows the base that TVs without Dolby Vision play (*DV · HDR10*), profile 5 without an HDR10 base gets a warning, and HDR10+ is recognized in files as well as on Blu-ray.
- **Job editor (beta):** create a job from a source in Prepare and send it to the queue. The editor has the tabs of the HandBrake GUI – title and range, Summary, Dimensions, Filters, Video, Audio, Subtitles, Chapters – with option lists from the Manager's HandBrakeCLI, and shows the resulting HandBrakeCLI command from the same converter the workers use. A job is built like the HandBrake GUI builds it (track selection, Auto Passthru, picture size), the work in progress is saved as you go, and a check before sending warns about the same output name in the queue or in Outputs. On Blu-ray, DTS-HD MA with its DTS core is one track *DTS-HD MA + Core* in the list of source tracks; *Split* next to it keeps the core as one more track, and the codec list also offers the core alone. Another source track keeps being copied, and a track converted to AC3 gets the channels of the source (up to 5.1) and the bitrate of the fallback AC3. Passthrough tracks show the mix, sample rate and bitrate of the source. On a phone the editor shows an overview and sends the job.
- **Edit jobs in the queue:** *Edit* on a waiting, paused, stopped or failed job in the queue opens it in the same editor – jobs imported from the HandBrake GUI too. The job keeps its number and place in the queue, no worker takes it while it is open, and a stopped job stays stopped until *Back to queue*.
- **Jobs ready to send in Prepare:** every loaded film gets its job right away – default preset, track rules and output name – and the list shows one row per film with its jobs, the preset, the output name and the audio and subtitles of the result. The state says what to do next: *Check* (with the reason – choose a preset, the first language is missing, the last encode failed…), *Ready*, *In queue*, *Converting*, *Converted* (with the date, kept even after the history is cleared), *Not found* or *Load error*; a click on *In queue*, *Converting* or *Converted* opens that job in the Queue or in Completed, where it pulses a few times. Filter by state, sort, and select several films to change the preset or RF, choose tracks again, add a 1080p version of 4K films, rename by template or send them to the queue in the order of the table.
- **Disc titles like MakeMKV:** the details of a Blu-ray or DVD list all its titles with a checkbox – each ticked title is a job. Labels from the structure of the disc tell the main film, other cuts, language versions, *Play all* (and what it is made of), trailers, short clips and duplicates apart, each title is compared with the main film (different start, end or middle and by how much), and HandBrake scans a title only when you tick it.
- **Previews (beta):** *Previews* under a disc title shows three small frames from the title (made only when you open them), and *Dimensions* in the job editor shows ten larger frames with the crop marked – as in the source (*Original*) or at the real output size (*After encoding*), fitted to the window or at 100 %. Frames come from films, Blu-ray and DVD folders and ISO images (Ultra HD Blu-ray with UDF 2.50 too) – only the small parts that are needed are read and the source is never changed – and HDR is shown in normal colors.
- **Film versions and bonuses:** a disc with several cuts asks which ones to convert, and each version gets an edition in its name (`{edition-Extended Cut}` for Plex) and its own 1080p version. Bonuses – on the film disc or on a bonus disc assigned to the film – get a type, a name and a *Digital* preset; a film with bonuses is saved into its own folder with the bonuses in subfolders for Plex, Jellyfin, Emby or Kodi, written there directly by the worker.
- **Workers help prepare jobs (beta):** the HandBrake scans of new sources run on the workers – up to 4 at once on each, also while encoding – and the Manager helps with larger batches. Each scan goes to whoever finishes it first, judged by how long earlier scans took on each computer, and the titles of one disc are scanned at the same time. Each worker card (and the Windows worker window) has *Help prepare jobs* – *Also while encoding* (default), *Only when not encoding* or *No* – and *Also when paused*; *Where to scan sources* in Settings → Prepare is *Automatically*, *Workers; the Manager only when no worker takes it*, *Only workers* or *Only the Manager*. A scan never stops or pauses an encode; workers older than 2.16.0 never get one.
- **Previews on workers:** previews are made like the scan – by a worker with FFmpeg from its tool set, otherwise by the Manager (right away when no suitable worker exists, else after about 10 seconds); they go before batch scans, and *Where to scan sources and make previews* in Settings → Prepare applies to them too. Workers older than 2.16.0 never get one.
- **Preview cache:** the Manager keeps preview frames in its data folder up to a limit (500 MB by default, 100–20 000 MB in Settings → Prepare) and removes the least recently used ones first; *Clear previews* deletes only these frames.
- **Film folders:** *Film folder* in Settings → Prepare puts only films with bonuses (default) or every film into its own folder, named by its own template (`{title} ({year})` by default, separate from the file name). A change applies to prepared jobs; jobs in the queue and files in Outputs stay as they are.
- **Series and cleanup:** episodes are grouped by season with one preset for the season or the whole show, remembered for new episodes. *Clean up converted and not found* removes rows from the list (never files), and converted films that left Inputs disappear by themselves after 7 days (can be turned off).
- **TV series on a disc:** a Blu-ray or DVD with episodes – recognized from its structure (*Play all* made of similarly long titles) or a season in its name – switches to *TV series* by itself, and *Disc content: Film / TV series* in its details switches it any time. The episodes are ticked and numbered S01E01… (series name, year, season and first episode can be changed, for example for the second disc of a season), one *Episode preset* applies to all of them, and they are saved as `Name (Year)/Season 01/Name (Year) - S01E01` for Plex, Jellyfin, Emby and Kodi, while *Play all* stays unticked. Extras go into the series folder by type, or into *Season 00* as specials (Settings → Prepare).
- **Choose jobs one by one in Prepare:** every job of a film or disc (film, 1080p version, bonus, episode) has its own checkbox, and *Preset*, *RF*, *Choose tracks again* and *Add to queue* work on the selected jobs – a ticked film means all of its jobs. The *Preset* column has a menu in every job with your favourite presets (a star in the Presets window), the HB Cluster presets and the presets of the *Which preset when* table; *More presets…* shows all of them.
- **Settings → Prepare:** default preset, deinterlacing of interlaced sources (on by default, off in the *Exactly like HandBrake* profile), scans at once, track rules (languages and their order, other languages, commentaries, a fallback AC3 for each language, subtitles forced → full → SDH), audio within a language from the best quality (TrueHD, DTS-HD MA … AC3) or as in the source, 1080p version of 4K films, output names by a template for Plex, Jellyfin, Emby, Kodi or your own (off by default = name of the source), hidden short titles (120 s like MakeMKV) and the bonus preset.
- **Picker and editor:** one click selects a film or disc and opens a folder; the picker shows what is already in the list, in the queue or converted, with search, sorting by a click on a column heading and a checkbox that selects everything shown. The editor has *Add to queue and next*, an overview in *Summary* and a dot on tabs with changes.
- **Search in Prepare:** words from the film title and year, the file or folder name or the output name, with case and diacritics ignored; *Esc* clears the search.
- **Edit as a new job:** finished, failed and cancelled jobs in *Completed* open in the job editor as a copy, and *Add to queue as new job* adds a new job with a new number while the original stays in *Completed* unchanged; a finished file is never overwritten. A source that is already in the queue has *Convert again* in Prepare for another job from the same source (for example with a different RF).
- **Presets (beta):** the HB Cluster presets (4K, 1080p and SD *Analog* and *Digital*, *4K Purist*), the built-in HandBrake presets and your own presets imported from HandBrake (checked by HandBrakeCLI right away) or saved from the editor; rename, delete and export them back to HandBrake. The *SD* presets for DVDs and sources under 700 lines use a lower RF (the picture gets upscaled on the TV) and keep anamorphic dimensions, so a 16:9 DVD keeps all its lines.
- **AV1 presets (beta):** the HB Cluster presets also come in AV1 (SVT-AV1 10-bit) for 4K, 1080p and SD. *Digital* looks slightly better than H.265 and the file is about a fifth smaller. *Analog* removes film grain and the player adds it back from a description in the file, which usually makes it half to a third of the H.265 size; *Analog Original Grain* keeps the real grain (10–20 % smaller). *Codec: H.265 / AV1* in Settings → Prepare switches the whole *Which preset when* table at once. H.265 stays the default, because the player or TV has to support AV1.
- **Which preset when:** *Default preset for films* in Settings → Prepare picks the preset from a table – resolution (4K, 1080p, SD and DVD) × picture type (Analog, Digital, no year in the name) – with any HB Cluster, own or HandBrake preset or *Choose manually* in each cell, and adjustable year limits for Analog, Analog to verify and Digital; or one preset for everything, or you choose. Bonuses take the Digital column.
- **Sorting by column in Prepare:** click a column header (Film, Picture, Preset, Output, Status) to sort and click it again to reverse the order; *Sort* shows the same and also sorts by date added, year and size. Series stay together with their episodes in order, and the order is remembered.
- **Adding and ordering tracks:** below the audio and subtitle lists are *All remaining*, *Remaining in my languages*, *All remaining closed captions* and *Select again by the rules* (*Tracks* and *Reload* in the HandBrake GUI), and *Fallback AC3* next to a track adds one to it. Tracks can be dragged by their handle; a DTS core moves with its DTS-HD MA.
- **Encoding details in the output MKV:** global tags `ENCODING_PRESET`, `ENCODING_PRESET_VER`, `ENCODING_PARAMS` (encoder, RF or bitrate, preset, tune, resolution…), `ENCODING_SOFTWARE` (HandBrake version) and `ENCODING_DATE`, readable with ffprobe and kept by a later remux with mkvmerge or FFmpeg. Only technical values – never a name, computer or worker. On by default, with its own switch in Settings → Video Processing (the *Recommended* and *Exactly like HandBrake* profiles leave it as it is).

- **HB Cluster add-ons per job:** LPCM 1:1, the DTS-HD MA merge, forced subtitles as a separate track and removing empty subtitles follow the job, then its preset, then Settings. The editor shows them in a bar at the top of *Audio* and *Subtitles* with a label telling where each value comes from (*Settings*, *preset*, *manual*); an LPCM track offers *LPCM 1:1 / Convert / Drop*, and a change in Settings also applies to waiting jobs that follow Settings.
- **Deviations from Settings on the job card:** the Queue and Completed show when a job differs from Settings and why – Pre-Mux not done (low space in Temp with the numbers, failed ISO extraction, mkvmerge error, a job for part of the film, chosen by hand), LPCM 1:1 off by hand or done by HandBrake, an LPCM track converted to another codec, a removed fallback AC3, deinterlacing turned off.
- **Convert without Pre-Mux:** a disc job waiting for a worker with *Local disk* (Smart Pre-Mux) says so and offers *Convert without Pre-Mux* (two clicks); LPCM 1:1 still works – HandBrake stores it as PCM 24-bit with the same samples.

- **Episode names:** one template for episodes from files and from discs – *Episode name* in Settings → Prepare (`{series} - S{season}E{episode}< - {ep_title}>`, with a preview) and *Year in the series name* (off by default). With output names by template episodes go to `Series/Season 01` and keep their title from the file name; with names off, episodes from files keep their name and an episode from a disc is named `disc name - S01E02`. Episodes already in Prepare follow a change of these settings (a name changed by hand stays).
- **Confirm a season:** a season where no episode has the first language of the track rules (for example an English-only series) is confirmed once with *Confirm the season (… missing)*, and episodes loaded later follow it; an episode missing a language the others have still waits for a check.
- **Add to queue with jobs to check:** a film to check has *Add to queue anyway* right in its row – one click approves it and its warnings disappear. When the selection holds jobs to check, *Add to queue* says how many are ready and why the others wait (*1 ready, 1 waiting for review – Czech missing*) and offers *Only ready ones* or *Add anyway* (jobs without a preset or with an open disc decision never go).
- **External subtitles:** the encoding (UTF-8, Windows-1250, ISO-8859-2…) and the offset of an SRT or SSA file can be set for each track; the Manager guesses the encoding of the file (UTF-8, otherwise Windows-1250).
- ***(Modified)* explained:** hovering *(Modified)* next to a job's preset in the Queue and Completed shows what was changed from the preset; the automatic deinterlacing of Prepare no longer counts as a change.
- **Deinterlacing filter in Settings → Prepare:** for an interlaced source choose the filter (Bwdif – default, Yadif, Decomb), its preset and interlace detection; jobs from Prepare and *Turn on* in the job editor use it (the editor used to turn on Decomb).

- **Edit selected (beta):** a pencil next to the selected jobs in Prepare (and *Edit all* in the detail of a source with several jobs) opens one editor for all of them. A field with the same value shows it, different values show *mixed – no change*, and only the fields you change are saved – preset, RF, encoder preset, deinterlacing, denoise, sharpening, crop, resolution limit, track rules (again by the rules or *exactly like HandBrake*), the HB Cluster add-ons and *checked*.
- **Remember for a season or a show:** when the selection is a whole season (episodes from files) or a TV series disc, *Remember* keeps the changes for episodes loaded later – they get them right away, also after a preset change or *Reset to defaults*. The season row shows *Remembered: …* with *Edit* and *Forget*.
- **Convert again for a TV series disc** lists all episodes and bonuses of the disc with their state (in the queue, converted, ready) and creates a new prepared job for each one you choose, with the remembered settings of the season.
- **Another variant in the job editor:** like in HandBrake, *Add to queue* keeps the editor open (*In the queue as #123*); a change then prepares another variant – the job in the queue stays as it is – named after what differs (*Film - RF18*, *Film - RF18 Bwdif bob*). Closing the editor with a variant not sent asks whether to keep it in Prepare or discard it, with *Don't ask next time*; the choice is also in Settings → Prepare.
- **RF with a slider for several jobs:** *RF* in the selection bar and in the source detail opens a small window with a slider and a number (steps of 0.5) that shows the current range when the jobs differ.
- **HB Cluster in the preset window:** the cog next to a preset sets exceptions for that preset only – the HB Cluster add-ons (LPCM 1:1, DTS-HD MA merge, forced subtitles, empty subtitles) and the track rules: *by Settings* (default), own rules (languages and their order, other languages, commentaries, audio and subtitle order, fallback AC3 and its bitrates – for example Japanese first for anime) or *exactly like HandBrake*. New jobs and *Reset to defaults* use them; the export to HandBrake leaves them out.

- **Planned and real result of a job:** *Job details* lists what comes out of the job – the picture, every audio track and subtitles, each with its source and how it is made (unchanged, LPCM 1:1, fallback AC3, merged DTS core) – the same tracks as in Prepare and in the job editor. When the job is done, the worker reads the tracks of the finished file and the detail shows them next to the plan; a job whose result differs is marked *Differs from the plan* in Completed.
- **Worker updates in the Queue:** a worker that waits for an update (it finishes its jobs and takes no new ones), downloads, tests or restarts has its own violet line in the Queue, so it is clear why it does not take the next job.
- **Short help in Settings:** every option shows one sentence, and *?* next to it opens the full description; *Detailed help* in the left column shows all full descriptions.
- **New window of the Windows worker:** it looks like the web interface and has three tabs – *Jobs* with one card per job (the film, its source, what the worker is doing, speed and remaining time), *Settings* and *Log*. A bar at the top says when something needs you (folders not available, waiting for approval, an update) and has the right button; the window can be resized, stays readable at 100–200 % display scaling and shows up completely drawn – when it opens and when you switch tabs – instead of a black area that fills up bit by bit.
- **Shutting down, sleep and quitting a worker:** the worker tells the Manager before the computer shuts down or goes to sleep, before you quit it and when its container stops. Its jobs go back to the top of the queue right away without counting a failed attempt (before, they waited 5 minutes and three shutdowns ended a job with an error), and the worker card shows the reason instead of *Offline*. After waking up the worker continues the jobs nobody has taken.

- **Workers without shared folders:** leave the *Inputs* and *Outputs* folders of a worker empty (a laptop without access to the NAS; on Linux without the two volumes) and it works through the Manager by itself, nothing has to be turned on – before, the documentation promised that, but such a worker got no jobs. The source (a film, a whole disc folder, external subtitles added in the job editor) comes from the Manager and the result goes back; one folder can be set and the other left empty. A worker that has folders set but cannot see them for a minute (NAS share disconnected, a laptop away from home) switches to the Manager by itself and back once they are available; a finished film does not wait for the folder either. Folders cleared in the worker window or in *Add worker* stay empty even when the Manager has default folders.
- **Your languages:** the first-run wizard asks for your language and the others to keep in the MKV (audio and subtitles), and *Settings → Prepare* is the only place to change them – for the HB Cluster presets, also when exported to HandBrake, and for your own ones; with none chosen all tracks stay, and a film with audio in none of them keeps the best track of each language it has. After a change of the languages or the audio order in one preset, its window asks whether to change the other presets too.

- **Picture check after every conversion:** the worker compares the finished file with the source and with what HandBrake promised – HDR10, HLG, HDR10+, Dolby Vision, colors and bit depth. A file that lost its HDR, got other colors or fewer bits, or a Dolby Vision profile 5 film without its metadata is not saved and the job goes to another worker; a lost Dolby Vision or HDR10+ with HDR10 intact is saved with a label on the job card, and *Job details* shows the picture of the source, the plan and the file.

### Changed
- **Tool sets:** HandBrakeCLI for Linux keeps Dolby Vision (profiles 5, 8.1 and AV1 10) and FFmpeg reads AV1 sources on Linux and Windows. Every new tool set is tested by converting Dolby Vision and HDR10+ samples before it is published, and every download for it is checked by its signature or a fixed checksum.
- **The *Recommended* profile** in Settings → Video Processing no longer turns off the DTS-HD MA merge (beta); *Exactly like HandBrake* still does.
- **Job editor:** a larger window on large screens with text that grows with the window, and *Dimensions* shows the preview next to the settings.
- **RF in steps of 0.5** like the HandBrake GUI – the RF slider in the editor and the RF choice for several films; any decimal value can still be typed.
- **Select all in Prepare** selects only the rows shown by the filter and the search.
- **One look across the web interface:** the same buttons, labels, fields, tables and windows on every tab and on phones, with consistent spacing and sizes. The Inter and JetBrains Mono fonts come with the Manager, so no internet is needed.
- **DTS-HD MA and its core in the editor:** *Merge* and *Split* sit next to the track and apply to that track only, every split pair has its own color and bracket, and a copied DTS-HD MA says that its core is inside.
- **Summary in the job editor:** *What you get* shows the output file, picture size, preset, video, audio and subtitles at a glance with *Edit ›* links to each tab, next to a large preview.
- **Workers side panel** only uses the free space beside the content (windows from about 2240 px wide), so the content no longer moves or gets narrower; smaller windows show the compact badge instead. The side panel and the Settings menu stay in view when the page scrolls.
- **Tab bar:** the middle group (Workers, Monitoring, Live Logs) sits in the middle between the first group and *Settings*, and nothing moves when *Settings* opens or is hovered.
- **Completed:** the column headers sort the list, and the worker column is wider so worker names fit.
- **Short labels in the Queue:** why a job is back in the queue, waits for Pre-Mux, for space in Outputs or for another worker is a short label; the whole explanation shows when you point at it or tap it.
- **Prepare:** the action buttons all have an icon and the same width, so the column does not move when a state changes; the audio and subtitles of the result are labels like those of converted films – one per track, with the result (*→ passthru*, *→ AC3 448 5.1*) and subtitle flags in a lighter color – on phones too. On phones the header puts *Add sources* first, shows the states as a grid of tiles with their counts and gives every control the same touch-friendly size.
- **Video in the job editor:** the left card is only as wide as it needs, every label fits on one line and the encoder options sit in two columns, so the whole tab fits a 1366 × 768 window without scrolling.
- **Interlaced sources:** deinterlacing (Settings → Prepare, on by default) uses Bwdif with comb detection instead of Decomb and is turned on whenever the disc structure, the file itself (ffprobe) or HandBrake reports interlaced video (1080i, 576i, 480i; DVDs always) – before, the HandBrake scan could hide what the file reported. Only frames that really are combed are changed.
- **The same top in every tab:** the first panel of every tab has the same spacing and padding, and its state filters, buttons and fields are larger and easier to read; the Settings menu lines up with the top of the page. The introduction of Prepare shows until you click *Got it*, then it is under the *?* icon next to the title.
- **One kind of icon button everywhere:** the tab toolbars, worker cards, the selection bar and the source detail use the same square icon buttons with a label that pops out on hover, as in the Queue – one size, the icon in the middle; filters (funnel), presets, sorting and clean-up (broom) have their own icons.
- **Toolbars without titles:** every tab starts with its state on the left and its tools on the right; search and filters open under the magnifier (Queue, Completed, Prepare, Live logs), and *Per page* moved next to the page buttons.
- **One selection bar:** selected jobs in the Queue, Completed and Prepare share one floating bar at the bottom with the same icon buttons.
- **Prepare (was New jobs):** the jobs of a film or disc hang under it like a tree in a file browser, with an arrow to expand; the source detail has the same actions as the selection bar (preset and RF of all its jobs, track rules again, 1080p version, name by template, remove from the list); jobs that remove interlacing show it in the list. The tab now comes first (Prepare → Queue → Completed; on phones Prepare is in the bottom bar and Monitoring moved under More), and the global search (magnifier, */*) also finds sources in Prepare.

- **Fallback AC3 for each language:** every language whose best track does not play everywhere (TrueHD, DTS-HD MA, LPCM, FLAC, ALAC and by default lossy DTS) gets one AC3 with the same number of channels (at most 5.1); an AC3, E-AC3 or AAC track of the language with the same channels is enough. Settings → Prepare: every language / first language only / off (until you set it, only the first language of the film when no languages are chosen), 5.1 at 448 or 640 kb/s, 2.0 at 224–448 kb/s (320 by default), mono at half of it. The track is named *Compatibility Track*; the name can be changed in the job editor.
- **Free space for Pre-Mux** is counted from the expected size of the output (RF and length, at most 0.6× the stream) plus 10 GB instead of a fixed 85 GB for every 4K job, plus room for the intermediate files (a disc folder 1× the stream, an ISO 2×).
- **Encoding details** (`ENCODING_PARAMS`) also list the filters (deinterlacing, comb detection, denoise, deblock, sharpening…) and the HB Cluster add-ons of the job.
- ***Add to queue* for many jobs** writes one line to the Manager log instead of two per job.

- **Prepare tree:** a film or disc with more jobs always lists all of them – sent, converted and prepared – each with its own state, and the source shows a summary (*In queue 1 · Ready 2 · Converted 1*). After sending, the audio and subtitle columns are labelled *Source* when they show the tracks of the source.
- **Selection bar and source detail** show the current preset and RF (*mixed* when they differ) instead of an empty choice; the preset and RF of a selected film change the film and its 1080p version, bonuses only when selected themselves. A selection hidden by the filter shows *+N hidden*, and actions without jobs are greyed out.
- **Remove a disc title** (another cut, bonus, episode) in the editor unticks the title for good; *Reset to defaults* is a separate button. *+ 1080p version* is offered only for 4K sources, and the detail of a file no longer shows disc controls.
- **Drag and drop in the Queue** also works with the *Waiting* filter and with a search that shows a continuous part of the queue; otherwise the queue says why it is off.
- **RF slider in the editor** goes like in HandBrake – higher quality to the right, with labels at both ends; encoders without a quality setting no longer show RF 0–51.
- **Two-click confirmation** also for deleting duplicates.

- **Worker approval:** with worker approval on, a worker acts only under its own name – a request in the name of another worker (its settings, jobs, uploads and downloads through the Manager) is refused and logged once as a *[SECURITY]* line. A worker renamed while approval was off stays approved under its new name when approval is turned on. Workers without approval work as before, with no tokens.
- **Windows worker package with tools:** the web interface asks the Manager to prepare the Windows tools first and waits for them itself, so the download no longer waits up to 150 seconds in one request (a proxy such as Cloudflare closes it after 100 seconds).

- **Previews in Dimensions** show the picture *After conversion* by default; click or hold the picture to see the *Original* and let go to come back. The next frames are prepared ahead, so switching frames no longer flickers.
- **Source detail in Prepare:** for a source with several jobs (episodes of a TV series disc, a film with bonuses) *Edit* becomes *Edit all (N)* and opens *Edit selected* for all of them; one job is edited with *Edit ›* next to its title. The job editor and the other windows opened from the detail return to it when closed (*Close*, ✕, Esc, Back), and *Confirm season* for episodes without the first language is in the detail too.

- **Job cards in the Queue, Completed and search results:** the output name is the title, so episodes from one disc are told apart, with the source and its title number below it. Audio and subtitles are an icon with the number of tracks and the best audio (*TrueHD Atmos*, *DTS-HD MA*, *LPCM*, *FLAC*…); pointing at it, or a tap on phones, lists every track. A waiting job no longer offers *Stop* (*Postpone* and *Delete* stay).
- **Main action with text:** *Add .json*, *Add sources*, *Add worker* and *Add to queue* show their text, the other toolbar buttons stay icons with a label on hover; *Find duplicates* is directly in the toolbar of the Queue.
- **Monitoring:** the first tiles show when the queue will be done and the speed of the whole cluster, the processor tile adds the load of graphics cards, and running jobs are listed by output name with a link to the Queue.
- **Live logs:** *Copy* copies the lines shown, and *Clear* deletes only the logs of the chosen sources (before, always all of them). On phones the time and source are above the text.
- **Saving in Settings:** switches, choices and numbers are saved right away and *Saved* shows next to the changed option instead of in the corner of the page; text fields and *Network & access* share one bar with *Save* and *Discard*.
- **Phones:** every job in Prepare has its own *Edit* and *Add to queue*, the source detail, the selection bar and waiting jobs keep the main actions in one row with the others under *⋯*, warnings sit in a row under the header, and a button waiting for the second tap shows the question inside it.
- **Search** counts the results in Prepare too, and previews appear sooner (the page asks for finished frames after 0.35, 0.5 and 0.8 seconds, then every 1.5 seconds).
- **Windows worker settings** are saved right away, only the connection (Manager address, name, folders) has *Save and check*; uninstalling asks in the window and says what happens to running jobs and to finished films not saved yet. The *Show log* option is gone – the log has its own tab.

- **Transfers through the Manager** resume where they stopped after a network outage or a restart of the Manager or of the worker, instead of starting again or failing the job. The result is sent in parts, so a reverse proxy that limits the size of a request (100 MB at Cloudflare, 1 MB in nginx by default) no longer breaks them.
- **Address of the Manager in a worker:** when the Manager does not answer at the address set in the worker, the worker tries the same name behind a reverse proxy (`https://` without port 8383) or directly on port 8383, and the addresses that worked before – a laptop switches between home and elsewhere by itself, and a worker gets past a proxy that is down.
- **Storage of a worker:** the worker card and Monitoring show *Through the Manager* – blue when the worker has no folders set, orange when it cannot see them, with what to check. When the Manager cannot see its own Inputs folder either, jobs for such workers wait instead of failing one after another.
- **Workers during a Manager update:** the Manager tells its workers before it goes away to update itself, so they no longer show a red exclamation mark and *Manager not responding*. The worker window says that the Manager is updating, and the log says which version it came back with, or that the update failed. Without an answer for 5 minutes it counts as an outage again.

### Removed
- ***Browse* in Add worker → Linux:** it listed folders inside the Manager container, not on the computer of the new worker, so the generated docker-compose could point to folders that do not exist; type the paths on the worker's computer instead (an example is under the fields). The Manager no longer lists its own folders to the web interface.

### Fixed
- **HDR option in the job editor:** *Video → HDR* (HDR10+ and Dolby Vision) now changes the result of jobs from Prepare and of jobs changed in the editor. The HandBrake GUI stores this option in its queue but does not use it, so a job imported from the GUI keeps converting like in the GUI until you change the option.
- **Dolby Vision from a UHD Blu-ray:** on these discs Dolby Vision is in a second video stream, which a conversion straight from the disc cannot carry – only Smart Pre-Mux keeps it (the new tool sets convert it to profile 8.1). A disc job converted without Pre-Mux now says so on its card, and the film keeps HDR10 as before.
- **Time estimate of AV1 jobs** (SVT-AV1) was about three times too long until a worker had finished its first AV1 jobs.
- **Blu-ray title numbers:** before encoding a Blu-ray, the worker checks that its HandBrake has the job's playlist under the job's title number; when HandBrake numbers the titles differently, or lists the job's playlist only as an identical copy of another playlist, the title with the same content is used, otherwise the job stops with a clear error instead of encoding a different title.
- **Picture size set by hand** (*Optimal size* off in the HandBrake GUI) is kept; before, the job was encoded at the largest size the resolution limit allowed.
- **Chapter names** changed in the queue are written to the output.
- **Deleting a worker** needs a second click when *Require two-click confirmation* is on, like other irreversible actions.
- **Manager log:** a worker connected through a tunnel no longer gets a "new IP address" note every hour.
- **Logo and header right after the Manager starts** stay calm while the workers are still connecting instead of turning red, and the logo tooltip says why it is red.
- **Blu-ray discs with upper-case file names** (for example `00800.MPLS`) can be scanned and encoded on Linux; HandBrake reads them through a temporary set of links, the source is never changed.
- **Windows worker window while waiting for an update:** a worker that keeps encoding after a Manager update no longer shows *Disconnected* until the encode ends.
- **Square buttons** (for example *Job details* in Completed) no longer show the first letter of their label next to the icon when they have keyboard focus.
- **Bulk worker controls:** the *CPU Power Mode (All)* card no longer overflows on narrower windows.
- **GPU slots on the worker card** keep the number you type; before, the page refresh every two seconds could put the previous number back before it was saved.
- **DTS cores in MKV files with several DTS-HD MA tracks** are paired with their own DTS-HD MA in the editor; before, the core of one track could be shown with the next DTS-HD MA.

- **Forced subtitles keep the forced flag:** HandBrake does not write it to the MKV, so players did not turn these subtitles on by themselves. The worker now sets it after the encode – for tracks forced in the source (queues from the HandBrake GUI included), files named `….forced.srt`, *Forced only* tracks and the separate forced track. A source that already has forced picture subtitles as a track of its own no longer gets the same track twice. *Extracted* in Completed counts only tracks HB Cluster really added.
- **Dolby Vision lost without a word:** HandBrakeCLI without the Dolby Vision library (the Linux tool set so far) drops it silently – the film keeps HDR10, and a source without an HDR10 base (profile 5, some streaming releases) ends up with wrong colors. The new Linux tool set keeps it; a worker with an older HandBrakeCLI notices the loss in the first seconds and stops, the job goes back to the queue without counting an attempt and waits for a worker that can keep it; the card says so. A source without an HDR10 base is also stopped when the encoder of the job cannot write Dolby Vision.
- **Audio in the job editor:** a long track name no longer pushes the other columns out of the window or under the buttons.
- **LPCM from Blu-ray discs** is kept 1:1 when LPCM 1:1 is on – jobs from Prepare got only an AC3 (HandBrake 1.11 reports Blu-ray LPCM with another codec number). Without Pre-Mux (a disc image, a job from the middle of the film) HandBrake stores it as PCM 24-bit with the same samples.
- **Stereo sources** get a stereo AC3 at a stereo bitrate; before, the preset's 5.1 at 448 kb/s was shown and the result was stereo at 448 kb/s.
- **Audio order "highest quality first"** puts Blu-ray LPCM, PCM, 24-bit FLAC and ALAC with the lossless tracks; before, Blu-ray LPCM ended up after AC3.
- **Pre-Mux of an ISO** whose main playlist contains a very small clip (for example a one-second clip of 30 kB) no longer gives up and reads the ISO directly: the clips are checked by their exact size, a missing clip is extracted again, the 7-Zip result is logged and the progress follows 7-Zip instead of jumping to 99.5 %.
- **Prepare scans on Windows workers** whose Inputs is the root of a network share (`\\server\share`) no longer fail with "no access"; a worker that cannot reach the sources gets no scans for 10 minutes, its card says why and the log shows the reason once instead of a line per scan.
- **Live logs:** deleting the log of one worker can no longer freeze the whole Manager log when the log file cannot be written (for example a full disk).

- **Discs in a collecting folder** (`radarr`, `complete`, `downloads`…) are named after the disc (*Devils Own*) instead of the folder (*Radarr*); episode ranges like `S01E02-4K`, Czech season folders and years of series folders are recognized correctly.
- **"Converted earlier"** is counted per job: one converted episode no longer marks the other episodes of the disc, and jobs prepared before this version get the new details when loaded.
- **Series preset chosen before all episodes were loaded** applies to episodes loaded later too, and setting the episode preset back to *Default* returns the default preset.
- **Waiting jobs from files** show the input bitrate right away – jobs from Prepare and from the HandBrake GUI.
- **Job editor:** the last change is no longer lost when the editor is closed while saving, and a job is not sent with an unsaved change; deleting a merged DTS-HD MA also removes its core and the arrows move the pair together; Foreign Audio Scan stays burned in; the *After encoding* preview of a rotated picture is no longer distorted; a typed output name survives a preset change; a new encoder gets its default preset; *Average bitrate* without a number shows a check instead of *undefined kb/s*; editing a waiting job keeps its name and external subtitles and checks the output name and audio before saving.
- **Settings:** *Test SMB and save paths* no longer drops other unsaved changes; leaving Settings or closing the page with unsaved changes warns; *Network & access* keeps unsaved changes when you switch sections; *Use {IP}* adds the proxy to the list instead of replacing it; deinterlacing in Prepare no longer switches Video Processing to *Custom*.
- **Messages** show above open windows and above the selection bar.
- **Monitoring** shows the Manager storage as OK only when Inputs and Outputs work.
- **Linux worker after a short Manager outage** switches to an address found on the network only when the Manager answers there; before, with the web port mapped to another number, it could save an address without the Manager and never come back.
- **Texts:** Czech labels instead of English ones (*Stop?*, *Del?*, Manager tools, copied paths), *[SECURITY]* lines of the Manager log in the language of the Manager, current descriptions of the tool sets and *Monitoring* instead of *Statistics*.

- **Outputs as *HTTP RELAY* for 5 minutes every 6 hours** on a Windows worker: right before checking access the worker cleaned old test files in Outputs, and Windows then kept the old folder listing for 10 seconds. The cleanup now runs after the check, and the worker waits up to 12 seconds for the Manager's test file when Outputs worked before.
- **Uploads through the Manager:** the space reserved for an upload no longer expires after 3 minutes while the upload is still running, so a second large upload can no longer fill the disk.
- **Linux worker updates:** a Docker socket error during an update no longer stops the worker, an update helper that could not start is removed, and the new container starts only when the old one has really stopped.
- **Prepare:** *Load again* while a source is still loading is no longer lost; Blu-ray titles renumbered by HandBrake keep the right main film; a disc with two *Play all* titles (two languages) stays a TV series; a DVD title identical to the main film is a duplicate, not another cut; a one-time failure of `HandBrakeCLI --version` is retried after a minute (before, scans went to workers again only after a Manager restart); previews stop together with their tools and unfinished preview files are removed.
- **Job editor and presets:** presets from an older HandBrake are converted one by one and the ones that could not be converted are reported (before, a preset could be saved under the name of another one); a deleted own preset is also removed from Settings, series, favourites and prepared jobs; damaged preset files and out-of-range crop, pixel aspect or numbers give a clear message instead of error 500; *Add to queue as new job* sent twice at the same moment adds one job; output names and folders reserved by Windows (`CON`, `NUL`, `COM1`…) get an underscore right after the name (`CON_.2024`).
- **Database:** a locked database while saving returns *busy* instead of error 500, and idle workers asking for a job no longer lock the database for writing.
- **Login page:** after too many attempts it counts down the real waiting time (1, 5 or 15 minutes) and disables the buttons, for passkeys too.
- **Prepare with hundreds of sources and Live logs** react faster: the search filters 150 ms after the last key, sorting and the *Preset* menu are computed once, and the log is no longer processed again every 2 seconds.
- **Tool sets:** a `tools.json` of another set attached to an uploaded archive is refused with an explanation, and an unverified archive uploaded again stays unverified.
- **Builds on GitHub:** a GitHub cache error no longer fails an image build, pushing images, creating tags and starting builds retry after a short outage, an unfinished tool set draft no longer blocks the next tool set, a failed *Build* or *Tools* run re-runs its failed jobs once by itself, and the README of the Windows worker release has Windows line endings.

- **Windows worker version:** a synchronization of the package files no longer writes the new version to the `VERSION` next to *HBWorker.exe* before the program itself was updated; a worker already showing a wrong version corrects it after its next start.
- **Pre-Mux on Linux from a Blu-ray folder with lowercase names** (`bdmv/playlist`, `bdmv/stream`): mkvmerge gets the playlist through the same folder view with the right names that HandBrake uses (the source is not changed); before, mkvmerge did not recognize the playlist and the job was converted straight from the disc.
- **Converted jobs of a removed source:** a source added after another one was removed from Prepare could show that source's sent and converted jobs and warn *converted before* (Blu-ray folders showed the conversions of removed REMUX files). Removed sources now let go of their jobs, new sources never reuse their number, and mixed-up records are fixed when the Manager starts.
- **DTS core listed twice in Prepare:** with *Merge DTS-HD MA with its core* on, *Audio in the result* no longer shows the DTS core as another track of the result, and the *Audio* tab of the job editor counts only the tracks of the result.
- **Bonus disc suggestion:** a bonus disc inside a collecting folder (complete, prowlarr, radarr…) is no longer suggested for an unrelated film lying in that folder.
- **Windows worker update during a scan or previews:** the update waits until the running Prepare task is handed back and its tools are stopped; before, HandBrakeCLI could keep running after the worker closed and the task waited without a result.

- **Pre-Mux of titles made of clips with different formats:** an episode followed by a one-second clip with another audio format (PCM after DTS-HD MA) no longer stops Pre-Mux – mkvmerge cannot join them, so the worker takes only the picture of that clip and keeps the chapters; a longer different clip is never dropped, the job then converts directly from the disc. The worker log shows the real mkvmerge message, and the card says *No Pre-Mux* with the reason in one label.
- **Dolby Atmos, DTS:X and DTS-HD HRA** are named in the audio of the result (before, only *TrueHD*, *E-AC3* and *DTS-HD MA*).
- **Smart Pre-Mux** that could not be turned on, because no worker can do it, says so instead of *Saved*.
- **Finished film when a worker stops:** a film that is already encoded but not saved to Outputs yet stays on the worker's disk and is saved after the next start; it used to be deleted and encoded again. Meanwhile the queue shows it as *Waiting for Worker*, not as a full disk.
- **Paused job of a worker that disappeared** goes back to the queue without counting a failed attempt.
- **Quitting the Windows worker** during an encode deletes the copy of the film in Temp right away; it used to stay there until the next start.
- **Stopping a Linux worker** while the Manager does not answer takes a few seconds – the worker used to wait for the answer and Docker killed it before it could clean up.
- **First-run wizard of the Windows worker:** the choice to start with Windows only as an icon next to the clock is used; the worker ignored it until it was set again in the window.

- **Worker behind a reverse proxy:** when the Manager address starts with `http://` and the proxy redirects it to `https://`, the worker takes over the new address. Before, it looked connected, but nothing it sent arrived – progress, log lines or the finished job.
- **Outputs unavailable on a worker with another account:** the test file the Manager leaves in Outputs during the storage check could be read only by the Manager's own user, so a worker that mounts the share as someone else (NFS with `root_squash`, another NAS account) did not see Outputs as its own and got no jobs.
- **Linux worker without the `/outputs` volume** sends the result through the Manager; before, with HTTP relay turned on, the film could stay inside the container and disappear with its next update.

- **Progress after coming back to the page:** when you return to the browser tab, or to the Queue from another tab of the Manager, the percentages, bars and times are right at once. Before, they ran from the old value to the new one for a few seconds and the bar could jump by 20 %.
- **Worker log with names of texts instead of sentences:** a worker that can neither read nor replace its file with texts uses the texts of the Manager from memory, and it downloads them only when its own are missing – before, at every start, even over newer ones.
- **NAS outage:** a job a worker had just taken when the source folder disappeared for the Manager too waits in the queue again; before, it ended with *source missing*.
- **Subtitle files with a comma in the path** (for example *Lock, Stock and Two Smoking Barrels*): HandBrake split the path at the comma and the conversion ended with an error; the path is now passed so that HandBrake reads it whole.
- **Two burned-in subtitle tracks:** HandBrake burns in only one, so the first is burned in and the others stay ordinary subtitle tracks, which the output check and the forced-subtitle flags now count correctly.
- **Results saved through the Manager:** reserved Windows names (CON, NUL, COM1…) in folder and file names get an underscore, a name with control characters is refused, and a Manager restart right after saving no longer leaves a second copy *[ID …]*.
- **Keeping the computer awake:** a Windows worker keeps its computer awake only for jobs it would really get – not for a job open in the editor, a Dolby Vision film it cannot keep, or while it cannot reach its folders.

- **Choosing sources while the NAS is slow:** the source picker shows a spinner with the seconds it has waited, *Up one level* and the path at the top work even while a folder is loading, it waits up to 2 minutes and then offers *Try again*. Before, a slow folder ended after 20 s with *Action failed*, and the window could not be left. The Manager log notes every folder that took longer than 10 s.
- **ISO images 7-Zip cannot open:** an ISO with a non-standard file system is now read by HandBrake as a single file – with a note that it has no chapters or track languages – instead of ending with *Loading error*. A damaged or incomplete file gets a plain sentence, and the tool output is under *Technical details*, shown once.
- **Removing a second job of an episode** created by *Convert again* removes only that job; it used to untick the episode on the disc although it was converting.
- **Deleting your own preset:** jobs in preparation that used it get the preset from the *Which preset when* table; before, they had no preset and kept the name of the deleted one.
- **Narrow windows and phones:** drop-down lists keep their text on one line (the audio tab of the editor), the action buttons in Prepare no longer cover the *State* column, the worker name and version in *Finished* no longer overlap the film, and the labels of unavailable encoders, 4K and duplicates in the queue open their explanation on a tap.

## [2.15.0] - 2026-12-07
### Added
- **Tool sets from GitHub:** HandBrakeCLI, FFmpeg, MKVToolNix and 7-Zip are built and tested by GitHub Actions in this repository for Linux x86-64, Linux ARM64 and Windows x64 and published as tool sets (`tools-…` releases with the complete source code). The Manager downloads only the platforms your cluster uses, checks their SHA-256 and hands them to the workers. A release uses the tool set it was tested with, `:dev` follows the newest one, and new tool versions can come as a small release (for example 2.15.1) without waiting for the next HB Cluster version. Without internet, upload the archives in Settings → Tools → Advanced.
- **Graphics card encoding on Linux workers (beta):** NVIDIA (NVENC) and Intel (Quick Sync) on x86-64 Linux workers. *Workers → + → Linux* adds the right lines to the compose file, and *How to enable* on the worker card shows what is missing (compose lines, the PERFMON permission for the Intel load, the Debian setting described in the documentation). The worker works around a HandBrake 1.11 bug that prevents Quick Sync decoding on Linux.
- **Manual job actions in the Manager log:** stopping, re-queueing, postponing, pausing and resuming jobs, *Upload now* and resolving duplicates are logged with the job number and name.
- **Graphics card load in the Windows worker window** and **icons for dashboards** such as Homepage and Homarr (`docs/brand/icons`).

### Changed
- **All workers use the same tools:** a worker takes films only when it has the tool set for its platform, and other installed copies of HandBrake, FFmpeg, MKVToolNix or 7-Zip are no longer used. Switching to a new tool set interrupts no running encode.
- **Track names come from the HandBrake queue:** audio and subtitle tracks get exactly the names they have in the queue, the same as when HandBrake encodes the job itself (*Mono*, *Stereo* and *Surround* are still left out). Before, audio tracks always got the name of the source track.
- **One shared source copy:** jobs on one worker with the same source share one local copy instead of each copying its own.
- **Jobs that HandBrake runs in several steps show the step** (subtitle scan, two-pass encode, finding the start of a part) next to the percentage, with the ETA of the step.
- **Deleting a worker** asks whether to also revoke its approval and delete its encoding history.
- **Clearer errors:** job errors include HandBrake's own error lines and name a crash (for example *access violation* or *SIGSEGV*), and a job whose output check failed shows which worker it waits for.
- **Web interface:** worker bubbles use icons, a worker waiting for approval stands out, and tooltips appear only for cut-off text.

### Removed
- **Building tools on Linux workers** (system build jobs and their settings, replaced by tool sets). The Linux worker image is much smaller.
- **Upgrade code for installations older than the public 2.12.0** (conversions from the 2.11 series, old Docker paths – use `LOCAL_TEMP_DIR` instead of `TEMP_DIR`). Upgrading from 2.12.0 or newer is not affected.
- **API addresses unused since 2.12.0:** `/api/stats/delete-worker`, `/api/v2/workers/download_windows_package`, `/api/binaries/check`, `/api/v2/system/github_check`, `/api/v2/system/github_update`, `/api/v2/system/update_status`, `/api/update/codesign/…`, `/api/v2/codesign/upload` and `/api/v2/security/workers/approval`.

### Fixed
- **Output check:** jobs no longer fail after the whole encode when HandBrake did what was asked – 5.1 or 7.1 audio mixed down to stereo, *Auto Passthru* with a fallback encoder, ALAC, LPCM, imported SRT, *Foreign Audio Scan*, DTS-HD MA listed as plain DTS. Checked against HandBrake 1.11.2.
- **MKV post-processing** no longer makes the first subtitle track the default one or adds a second default audio track, subtitle names with *Foreign Audio Scan* no longer shift by one track, it also runs when a job writes directly to Outputs, and DTS-HD MA merge (beta) no longer removes a lone DTS core.
- **Worker card after a Manager restart:** an offline worker shows its system, version, processor and graphics from its last connection instead of Windows, *v?* and 8 threads.
- **Blu-ray and DVD folders** are recognized as discs right after import, whatever the folder is called.
- **Graphics card decoding that fails at the start of an encode** no longer sends the same job to the same worker again and again – the worker encodes with decoding on the processor instead.
- **AMD graphics on Windows:** AMD encoders always get an encoder preset, so HandBrake 1.11 no longer crashes in the graphics card test or in jobs.
- **Logs:** worker log lines are no longer lost around an update or while the Manager is unreachable, every cancelled job is logged, and clearing the log of one worker also clears it from the log file.
- **Time estimates** are more accurate for graphics card jobs, paused encoders and ranges given in frames.

## [2.14.0] - 2026-12-02
### Added
- **Graphics card encoding (beta, Windows workers):** jobs you prepare in HandBrake with an NVIDIA NVENC, Intel Quick Sync or AMD encoder now run in the cluster. Such a job goes only to a worker that has tested exactly that encoder – it is never switched to another encoder or to the CPU, and CPU jobs below it in the queue are not held up. Jobs are converted the same way as in the HandBrake GUI, including two HandBrake preferences the exported queue does not contain (*decode the source on the graphics card* and *Intel QSV Low Power mode*) – set them in Settings → Video Processing as in your HandBrake. AMD encoders have not been tried on real hardware yet. Linux workers do not encode on graphics cards yet; this is planned for the next version.
- **Graphics card test and slots:** every worker finds its graphics cards and briefly tries each encoder its HandBrakeCLI offers; the worker card lists the cards with the encoders that work and those that do not (hover for the reason) and a *Test again* button. Each card has its own slots (default 1 job, 0 = the card takes no jobs), separate from the CPU slots, so one worker can encode on its CPU and on several cards at once. The worker's *Resolution* setting applies to CPU jobs only. When HandBrake fails with a graphics card encoder, the worker gets no jobs for it until it has tested it again – it does so by itself as soon as the card is free.
- **Where each job runs:** every job shows a *CPU*, *NVIDIA*, *Intel* or *AMD* badge (hover for the exact encoder, click to filter), and so does every job in *Now encoding*. A job that no worker can take says why: no worker has tested its encoder, or which worker it waits for and what stops it (asleep, offline, job intake off, 0 slots for that card, encoder paused, waiting to update).
- **Graphics card load:** Monitoring and the worker card show the load of every graphics card (its busiest part, as in Windows Task Manager), the share of HB Cluster jobs and the video memory, with a 5-minute graph. Windows workers measure NVIDIA, Intel and AMD; Linux workers NVIDIA and AMD, and for Intel only the share of HB Cluster jobs.

### Changed
- **Time estimates learn from finished jobs:** every finished job records how fast the worker really encoded it, and estimates use the most similar finished jobs (encoder, preset, filters, resolution, quality and power mode) together with the jobs running at the same time. Every waiting job shows its estimate with the worker it will probably run on and when it should start; Monitoring shows how accurate the estimates have been. Finished jobs already in the history are used from the start.
- **Jobs for part of a film:** the queue shows the length of the part (for example *00h 05m of 01h 35m*), the estimate counts only that part, and with *Copy source to local disk* on the worker reads just that part from the shared folder instead of copying the whole film first.
- **Clearer worker card:** the settings are split into *CPU* and *Graphics*, each with its load, slots and settings, with a manufacturer badge for the processor and every graphics card; hover *Power mode* to see what each mode does. *Use local disk* is now *Output to local disk first* and *Local Staging* is *Copy source to local disk*, both with a short explanation.
- **A failed job is retried on another worker first;** the same worker takes it again only when no other one is available or after 15 minutes. After a failed output check the job gets one more attempt, always on another worker.
- **Smoother progress of running jobs:** the percentage, the progress bar, the elapsed time and the ETA move continuously between the worker's updates (every 5 seconds), so a fast graphics card job no longer jumps by several percent at a time.
- **Live Logs keep their history** after a Manager restart or update and show all sources in your browser's time zone, so lines from the Manager and the workers are in the right order (on the screen and in the downloaded file). Deleted jobs are written to the Manager log.

### Fixed
- **Job numbers are never reused:** after you deleted the last jobs in the queue and imported new ones, the new jobs got the same numbers, and a worker that was offline at that moment could attach the result of a deleted job to a new one. The Manager converts its job table once when it starts (after a database backup); job numbers jump by 1000 once.
- **Jobs for chapters 1 to N:** the worker could treat such a job as the whole film, so the output check failed it on every attempt. The output check now compares the encode with the length of the part, and the speed statistics of partial jobs are corrected automatically.
- **No new job for a worker that is waiting to update:** while it finishes its running jobs before the update, the Manager no longer assigns it a job that it would not start.
- **Linux worker with its own Temp folder:** an update no longer copies finished encodes that wait for upload from your Temp folder to `/data/temp`, where nothing used or deleted them (a whole film each). This applies to updates from 2.14.0 on – the update to 2.14.0 is still done by the previous version. If your Linux worker uses its own Temp folder, `job_*` folders in its `/data/temp` are such copies and can be deleted.
- **Video encoder from the queue is never replaced:** a queue that names the video encoder only by its display name was converted with HandBrake's default encoder instead.
- **Smaller fixes:** Shift + click selects a range in Completed too; long windows (*Add worker*, job details, duplicates) keep their close button at the top while you scroll; header buttons no longer keep their label open after you turn job intake off or pause jobs; the queue estimate counts a 4K film encoded to 1080p with 2 slots, as the Manager does; the label of a pulsing button (for example *Stop?* on a running job) no longer shows a seam between the label and the button.

## [2.13.0] - 2026-12-01
### Added
- **ARM (arm64) support is in beta.** The Manager and the Linux worker run on 64-bit ARM (Raspberry Pi 4 / 5, ARM NAS); see [Workers → ARM](docs/workers.md#arm-arm64--beta). 32-bit ARM is not supported.
- **ARM (arm64) support, part 1 – workers and tools:** workers report their processor architecture, and the Workers tab shows an *ARM64* badge on ARM workers together with their board and cores (for example *Raspberry Pi 5 Model B (4× Cortex-A76)*). ARM workers get their own set of central tools (HandBrakeCLI, FFmpeg, MKVToolNix, 7-Zip): an ARM worker in your cluster builds it automatically, and the x86 tools are never touched – an ARM worker can no longer replace them with versions your x86 workers cannot run. Settings → Tools shows the ARM builder; *build all* builds the x86 tools first and the ARM set right after. A Manager running on ARM uses the ARM set for its own work (disc scans, FFprobe, 7-Zip).
- **ARM (arm64) support, part 2 – Docker images:** `ghcr.io/maseklab/hb-manager` and `ghcr.io/maseklab/hb-worker` are now published for both x86-64 and ARM64 under the same tags (`:dev`, `:latest`, version); Docker picks the right one on each device, nothing changes in your compose files – so the Manager itself can now run on a Raspberry Pi or an ARM NAS too. The ARM worker image leaves out the Windows launcher build tools, so it is smaller. Both architectures are built natively (no emulation), and every development build is tested automatically on a real ARM machine: Manager and worker start, the ARM tools are built (including HandBrakeCLI) and a short test video is encoded.

### Changed
- **Windows tools are ready in advance:** when no x86 Linux worker is online to build them (for example a cluster with only ARM workers), the Manager downloads the Windows tools by itself right away instead of reporting them as missing, so the first Windows worker can start immediately.
- **No needless re-downloads:** when the Manager downloads Windows tools, other workers no longer delete and re-download all their own tools – they only fetch what actually changed. A full re-download still happens after *Force complete reinstall*.
- **ARM workers encode with the same HandBrake as the rest of the cluster:** a new ARM worker gets no films until HandBrakeCLI is built for ARM, so it never encodes with the older HandBrake from its system packages (the result could differ from your other workers). The Workers tab shows *Waiting for tools* meanwhile. It waits only while a build for ARM is running or about to start, and at most 1 hour; if the build fails or is cancelled, the worker starts with its own tools right away.
- **Tools overview for ARM:** Monitoring → Tools shows the ARM64 tool set next to the x86 and Windows sets; the x86 Linux set is greyed out when no x86 Linux worker is in the cluster (it is not needed). The tool cards in Settings → Tools show the ARM64 version too, and *Upload a tool manually* offers the ARM64 set.
- **Build that can never start is cancelled:** a tool build waiting for a worker of a certain architecture (for example an ARM device switched off right after it joined) is cancelled after 10 minutes with a clear message, instead of blocking all further builds and updates.
- **Safer releases:** Docker images are published only when all four images (Manager and worker, x86-64 and ARM64) are built and tested; until then no tag moves. Releases are never cancelled halfway by a newer push.

### Fixed
- **Uploaded tools must match their set:** the Manager now refuses an uploaded tool that does not fit the set (an ARM program in the x86 set, a Linux program in the Windows set and so on), both from builder workers and from manual upload.
- **The Manager no longer uses a central tool it cannot run:** it tries each central tool once (again after every change) and falls back to its own built-in one when the tool does not run on it.
- **Button labels no longer stay shown without the mouse:** after the page changed under a resting mouse (for example after deleting a worker), a button label in the header could stay visible until you hovered it again.

## [2.12.3] - 2026-11-30
### Important
- **"Start before sign-in" on Windows workers is temporarily switched off.** It ran as a Windows scheduled task of the "S4U" type, and Windows has a known bug that deletes saved passwords while such a task exists: apps and browsers sign you out, and mapped network drives stop reconnecting after a restart. Workers that used it switch to "After sign-in" on their own after updating and remove the task (Windows asks for permission once). If you used this mode, sign in to your apps again and re-save your network drive password once; after that it stays. The mode will come back when there is a safe replacement.

### Fixed
- **Button labels:** no thin dividing line between the label and a pulsing button (for example the red *Stop?* confirmation or a paused job's *Resume*). While a confirmation is waiting, hovering a neighbouring button no longer draws its label over the confirmation: the confirmation steps aside and comes back when you move away.
- **Windows worker icon:** no orange warning on the taskbar for a while after start-up or an update. The first storage check often runs before Windows finishes the network connection; a short delay and the HTTP relay fallback no longer count as a problem.
- **HTTP relay is not an error:** a Windows worker that works through the Manager's HTTP relay (relay switched on, no NAS folders set, or chosen by the Manager) now shows a blue "Online (HTTP Relay)" state without a warning icon. Orange stays only for NAS folders that are set but cannot be reached.
- **Windows taskbar icon follows the state again:** the large taskbar icon now always shows the HB Worker logo, and the state appears as a small badge in its corner (like unread counts in other apps): orange or red `!` for a problem, green with the number of running jobs (for example `2` for two parallel encodes), an amber pause sign when you pause the running encode. Turning off job intake no longer looks like a pause: running encodes stay green (the tooltip says intake is off), and the amber pause sign appears only once nothing is running. No badge when the worker is idle. Windows 11 often ignored changes of the whole icon, so it could stay orange after the connection had recovered.
- **Windows worker and your own network drives:** when you have drives mapped to the same NAS with a different account, the worker no longer blocks them after Windows sign-in. It connects to the NAS under another name (its IP address, or the NAS name found in the network) and never disconnects your own connections. If no other name is found, the log says exactly what to change.

## [2.12.2] - 2026-11-30
### Changed
- **Setup wizard, step 3 (Video processing):** two simple choices instead of a long comparison: *Recommended* (as before) or *Exactly like HandBrake* (all extras off, the output matches desktop HandBrake). The detailed options are still there under *Show details*. Settings → Video Processing has the same quick switch, including *Revert to HandBrake behavior*.
- **NAS paths on Windows:** a missing `\\` at the start of a folder path is added automatically (`NAS\Video` → `\\NAS\Video`, also `//NAS/Video` and `smb://NAS/Video`), with a short format hint next to the fields.
- **Button labels:** pressing a button with its label shown lights up the whole shape at once, and the label above the button now also appears when Windows animations are off (for example over Remote Desktop) instead of the text sliding out sideways.

### Fixed
- **Windows worker icon:** the large taskbar icon could stay on a red `[!]` although everything was fine (for example after an update). A short storage check after start-up now shows an orange warning, like the status line in the window, instead of a red error.
- **FAQ:** how to keep your own mapped network drives working when they point to the same NAS as HB Cluster (Windows error 85 / 1219).

## [2.12.1] - 2026-11-27
### Changed
- **First-run wizard security:** Web sign-in and worker approval are now recommended and enabled by default in Step 1 of the onboarding wizard, with a single toggle to turn them off for a trusted home LAN (and still configurable anytime in Settings → Security).
- **Documentation & repository:** Local SVG README badges, clarified queue distribution vs. planned Turbo mode, clarified that `/var/run/docker.sock` is optional (recommended for zero-interruption self-updates), enabled GitHub Sponsors, and added structured GitHub issue templates.

## [2.12.0] - 2026-11-26
The biggest update since 2.11: optional web sign-in with worker approval, safe self-updates with automatic rollback, a Windows worker that starts before you sign in to Windows, and a reworked web interface for desktop and mobile.

### Highlights
- **Web sign-in (optional):** password, remembered devices and passkeys (fingerprint or face over HTTPS), optional access without sign-in from your home network, and support for reverse proxies and Cloudflare Tunnel.
- **Worker approval:** a new worker gets no jobs, settings or SMB credentials until you approve it. The setup wizard can pre-approve a new worker with a one-time code, and you can open a 15-minute window that approves new workers automatically.
- **Workers stay with their Manager:** every worker binds to its Manager and ignores any other Manager, including a spoofed one on the network.
- **Safe updates:** every update is checked with SHA-256, the new version is test-started first and the previous version comes back automatically if it fails. Each worker has an "Update now" button and waits longer after repeated failed attempts.
- **Windows worker before sign-in:** starts right after the PC boots, under your own Windows account, without a stored Windows password and without administrator rights.
- **New setup wizard in 4 steps:** language and shared folders, first worker, video processing options and optional web sign-in.

### Video processing
- **DTS-HD MA and DTS core:** a new option keeps only the DTS-HD MA track when the same language also has a separate DTS core track (Plex extracts the core on the fly when needed).
- **Burned-in subtitles:** HB Cluster can follow HandBrake's burn-in choice or keep all subtitles as separate tracks.
- **Smart Pre-Mux (BETA):** more reliable playlist detection on BDMV folders and ISO images, correct pairing of several tracks in the same language, and an automatic fallback to a direct encode when Pre-Mux fails.
- **Safer post-processing:** subtitles are never removed when FFmpeg cannot read them, an unreadable output fails the stream check instead of passing it, and MP4 / M4V outputs skip Matroska-only steps.
- HandBrake settings are passed through much more faithfully: multi-pass encoding, padding, Bwdif / Decomb / Comb Detect presets, custom denoise/sharpen/deblock/detelecine, Foreign Audio Scan, external SRT/SSA subtitles, audio sample rates/mixdowns/quality, WebM/MOV outputs, and queue breakpoints.
- Audio exactly as in HandBrake: "Auto Passthru" copies only the codecs ticked in HandBrake, and a passthru track that cannot be copied from its source is encoded with the fallback encoder instead of being dropped.

### Web interface
- Redesigned queue, completed jobs, workers, monitoring and settings, with tips shown once.
- Mobile layout with bottom navigation, working Back button and gesture, and "Add to Home Screen" support.
- Two-click confirmation for every action that cannot be undone, plus keyboard and screen-reader support.
- Duplicate detection in the queue, import of several queue files at once, database backups and faster history.
- All web libraries are bundled with the Manager, so the web interface works without internet access.

### Reliability and performance
- Stays smooth with more than 1,000 jobs in the queue.
- Finished or almost finished work is no longer lost after an outage, a cancelled job stays cancelled, and a late error report can no longer send a finished movie back to the queue.
- Existing output files are never overwritten and the Manager never writes into the Inputs folder.
- The Linux worker reconnects by itself after Docker restarts and respects Docker CPU limits (`--cpus`).
- **One installation per worker:** a second copy of the Windows worker offers to open the existing one, and uninstalling an old copy leaves the autostart and shortcuts of the new one alone. Two Linux containers can no longer share one data folder, and the Manager warns when two installations report under the same worker name.
- After a self-update, Docker Compose, Arcane and Portainer see the new image of the container again (they used to show a bare `sha256` instead of the version).
- After an update the Windows worker window comes back as it was – in the tray, minimized or open – instead of always opening.
- Workers connected through Cloudflare Tunnel or WARP no longer fill the Manager log with address changes.
- The write test in the Outputs folder no longer leaves `.hb_storage_test_*.tmp` files behind; old leftovers are removed automatically.
- The Manager uses its mounted data folder whether it is mounted at `/data` or `/app/data`, and warns in the log when the data folder is not a Docker volume (the database would be lost with the next update).

### Upgrade notes (from 2.11)
- Keep `/var/run/docker.sock` mounted on the Manager and on Linux workers: it enables one-click and automatic updates that never interrupt running jobs.
- Files in the Manager's `/data` folder now have strict permissions, and secrets are readable only by the Manager.
- Linux workers on 2.11 update automatically (through `docker.sock`) and bind to your Manager after the update.
- Windows workers on 2.11 cannot update themselves to 2.12: uninstall them once (`Uninstall_Worker.bat`) and install the new package from **Workers → +**.
- If you installed a Windows worker with version 2.11.3 to 2.11.4L, remove the old "MasekLab HB Cluster" certificate from Trusted Root Certification Authorities and Trusted Publishers (run `certmgr.msc`). The current version does not need it.

## [2.11.4] - 2026-11-16
Summary of the 2.11 series (2.11.0 to 2.11.4).

### Added
- **Two Docker images:** separate `hb-manager` and `hb-worker` images on GHCR with release channels `:latest` and `:dev`.
- **Cluster updates in two phases:** the Manager updates first and workers follow once their running jobs finish. Containers update themselves through `docker.sock`.
- **Add Worker wizard:** a ready-to-run Windows package or a Docker Compose file for Linux, with shared folders and SMB credentials taken from the Manager.
- **Windows worker package:** a clean folder layout, a small native launcher `HBWorker.exe`, a first-run wizard, desktop and Start menu shortcuts and an uninstaller.
- **Windows worker settings from the web:** autostart mode and shortcuts.
- **CPU control:** custom cores and threads (P-cores, E-cores, SMT), separate ECO and HYBRID ECO power modes and weighted job slots by resolution.
- **Linux workers:** one `/data` folder for everything, with automatic migration of older layouts.
- **Central tools** (HandBrakeCLI, FFmpeg, MKVToolNix, 7-Zip) stored on the Manager and built automatically, plus a real SMB connection test.
- New README, logos and commented Docker Compose examples.

### Fixed
- Lossless DTS core extraction and audio track pairing for Blu-ray ISO images with Smart Pre-Mux.
- Self-updates of Windows workers, recovery of jobs waiting for disk space or being copied, and no false "online" state when the NAS or VPN is down.
- Container detection on Synology (cgroup v2), a shutdown deadlock in the Linux worker and several race conditions in workers.
- Windows taskbar icon, sharp display across monitors with different scaling and CPU spikes while an update was postponed.

## [2.10.8] - 2026-11-10
### Added
- **Full `locales.js` Unification & OTA Worker Distribution:** Migrated all 267 remaining backend/worker strings (`manager_core.py`, `main.py`, `worker_core.py`, `worker.pyw`, `worker_linux.py`) and frontend notifications (`app.js`) into `locales.js` (525 keys across `en` and `cs`). Workers now download, verify, and store `locales.js` locally on disk during initial bootstrap and transactional OTA updates (`verify_and_stage_two_file_update`), allowing instant offline translation loading before network connection is established.
- **Sub-Version OTA Testing Support (`2.10.8-A`, `2.10.8-B`):** Extended version synchronization, regex stamping, and OTA update comparisons to support alphanumeric sub-version suffixes (`-A`, `-B`, etc.) for rapid iterative testing while keeping release notes consolidated under the base version.
- **Header Quick-Navigation Shortcuts:** Clicking the **HB Cluster Manager** title in the top header jumps directly to the *Queue* tab, and clicking the version badge (`v2.10.8`) opens the *Changelog* tab.
- **Video Stream Size & File Size Hover Tooltips (`videoStreamSizeTooltip`, `fileSizeTooltip`):** Hovering over the video bitrate badge or `%` savings badge in *Completed Jobs*, *Queue*, or *Global Search* displays the exact original vs. encoded video stream size in GB/TB alongside bitrates and stream-level storage savings; hovering over the file size badge displays original vs. encoded container size and total disk space saved.

### Fixed
- **Watchdog Queue Import Cleanup (`process_watchdog_file`):** Fixed an issue where `queue*.json` files placed in `/watch_dir` were not removed or archived after import, which could cause `poll_directory()` to re-import completed jobs. Processed files are now deleted (or renamed to `.imported` / `.error` on read-only mounts).
- **Cluster Intake Gate Log Messages (`api_v2_cluster_action`):** Fixed swapped `PAUSED` and `RESUMED` log entries when toggling job intake across all workers.
- **Database Models & GitHub OTA Coverage (`models.py`, `database.py`, `perform_github_self_update`):** Added `Job.is_paused` statically to `models.py`, added `HB_DATA_DIR` fallback support in `database.py`, included `models.py`, `database.py`, and `repair_premux_movies.py` in GitHub OTA self-updates, and stripped JS `//` comments before `ast.literal_eval()` when parsing `locales.js`.
- **Linux Binary Builder Container Cleanup (`process_system_build_job_thread`):** Added automatic cleanup of `/tmp/hb_staticx_venv` and `apt-get clean` / `/var/lib/apt/lists` in the `finally` block after compiling binaries.
- **Accurate Stream Bitrate Probing (`probe_media_bitrates`):** Added fallback calculation from MKV stream tags (`NUMBER_OF_BYTES` / `DURATION`) and codec-aware audio bitrate estimation for lossless/untagged audio tracks (`TrueHD`, `DTS-HD MA`, `FLAC`, `E-AC-3`, `PCM`) so container bitrate subtraction never inflates source video bitrate.
- **Smart Pre-Mux Multi-Track Audio Matching (`match_premux_audio_stream`):** Added `(hb_track, mode)` tracking so multiple audio tracks of the same language and channel layout (e.g., main track + commentary) bind to distinct streams in `premux_source.mkv` while still allowing dual passthrough + `AC3` compatibility encodes from a single lossless source track.
- **Exact Track Order & Language Preservation for LPCM 1:1 Passthrough (`build_postproc_ffmpeg_cmd`):** LPCM/PCM tracks muxed in post-processing now interleave at their exact original HandBrake queue position (`hb_audio_idx`) instead of being appended at the end, preserving language tags, track titles, chapter markers (`-map_chapters 0`), and `verify_output_stream_contract` ordering, including when combined with Smart Pre-Mux.
- **Restored Rich Worker Cards in Sidebar Mode:** Fixed the sidebar worker panel (`workersPlacementMode === 'sidebar'`) so it displays the full interactive worker cards (status dot, active/paused/idle badges, intake toggle, pause/resume button, and quick `All` filter reset) stacked vertically, matching the header worker bubbles.
- **Restored Settings UI Controls & Live Path Preview:** Restored the Left/Right sidebar position selector (`⬅ Left` / `Right ➡`), live output path preview (`ineffectiveExamplePath`) under *Ineffective Compression Detection*, and section descriptions from `v2.8.1`.
- **Streamlined Header Intake Button Label:** Removed redundant `(Gate Open)` / `(Gate Closed)` suffix from the header intake control button.
- **Persistent Worker Intake & Settings Across Updates/Restarts (`load_manager_config`, `save_manager_config`, `worker.pyw`):** Prioritized `/data/manager_config.json` over `/app/manager_config.json` so copying update files into `/app` never resets `smart_premux` or other user settings. Added automatic backup/restore of all worker policies (`is_enabled`, `power_mode`, `max_slots`, etc.) and `maintenance_mode` in `/data/manager_config.json`, plus local `accept_jobs` persistence and `pending_accept_override` synchronization in `worker.pyw`.
- **Outer Side-Docked Sidebar & Responsive Completed Jobs Layout (`index.html`):** Docked the worker sidebar in the outer side gutter (`max-w-[2160px]`) so `<main>` keeps its full `1600px` centered width on wide monitors. Redesigned the *Completed Jobs* list to dynamically reflow and stack metadata on narrower windows/monitors without clipping the right-hand action buttons or wrapping bitrate pills.
- **3-Row `Bitrate & Size` Display with File Icon & Separate `%` Badges (`index.html`):** Standardized the *Bitrate & Size* column into three distinct rows: (1) Video stream bitrate (`🎞 Mb/s → Mb/s`) + separate `%` badge, (2) File size (`📄 GB → GB`) + separate `%` badge, and (3) technical/status badges (`MKV Stats`, `LPCM 1:1`, `Pre-Mux OK/OFF`, subtitle status) on the third line.

## [2.10.7] - 2026-11-08
### Added
- **Unified Single-Source Localization (`/api/locales` & `locales.js`):** Consolidated all UI and worker translations into a single dictionary, eliminating duplicate bilingual strings across Python scripts.
- **3-Island Navigation & Expandable Header Controls:** Renamed the main tab to *Queue*. Both header action buttons (*Pause Running Encodes* and *Job Intake Gate*) now use compact monochrome vector icons that change color by state and smoothly expand with text labels on hover.
- **3-State Central Tool Manager Button & Relocated Clean Reinstall:** The main tool build button now accurately reflects three states: *All Tools Up to Date ✓*, *Update Outdated / Missing Tools*, and *Waiting for Workers to Finish Active Jobs to Sync*. Moved the *Force Complete Reinstall of All Tools* button into the *Expert Settings* section.
- **Direct Pause Button in Windows Worker GUI (`worker.pyw`):** Added a live *Pause / Resume* button directly inside the Windows Worker window and System Tray menu to freeze/unfreeze `HandBrakeCLI` in RAM without opening the web UI.

### Fixed
- **Strict AMD/Intel Multi-Core `ECO` Mode Enforcement (22/24 Threads):** Fixed an issue where `x265` / `HandBrakeCLI` ignored initial process affinity on high-core-count AMD CPUs. `ECO` mode now continuously enforces the `(cores - 2)` bitmask (`0x3FFFFF` on 24-thread CPUs) across the entire process tree (including `staticx` child PIDs on Linux and all worker handles on Windows) and injects `pools=N-2` when starting in `ECO` mode.
- **Enhanced Laptop Wake-Lock & Instant Reconnect (laptop workers):** Added `ES_AWAYMODE_REQUIRED` execution state flags and immediate heartbeat recovery after Windows sleep/wake events.
- **Codebase Optimization & Refactoring:** Streamlined database session handling, JSON payload parsing, and header manifests across `manager_core.py`, `main.py`, `worker_core.py`, and frontend assets while preserving 100% of existing features.

## [2.10.6] - 2026-11-07
### Added
- **3-Island Navigation Bar:** Grouped navigation tabs into *Video Jobs* (`Queue`, `Completed`, `Queue Import`), *Compute Nodes* (`Workers`, `Monitoring`), and *System* (`Live Logs`, `Settings`, `Changelog`).
- **Global Search Across Queue & Completed Jobs:** The top search bar now filters both the active/waiting queue and completed job history simultaneously, showing live match counters (`Queue: X | Completed: Y`) and an inline *Found in Completed Jobs* section.
- **Interactive Per-Tool Update Cards & Auto-Update Toggle (`auto_update_binaries`):** Added 4 dedicated tool cards (`HandBrakeCLI`, `MKVToolNix`, `FFmpeg & FFprobe`, `7-Zip`) showing installed vs. online versions with amber update highlights.

### Fixed
- **Smart Differential Tool Updates (`get_outdated_or_missing_build_targets`):** Updating tools now compiles/downloads only the specific outdated or missing binaries instead of rebuilding all tools.
- **Fixed `7-Zip` (`sevenzip_latest`) version forwarding** in system build tasks.

## [2.10.5] - 2026-11-05
### Added
- **Live Running-Job Freeze / Unfreeze (`⏸/▶` in RAM) & Local Temp Disk Guard (`check_live_pause_and_disk_guard`):** Individual and cluster-wide pause/resume of running `HandBrakeCLI` processes via `NtSuspendProcess` (Windows) and `SIGSTOP` (Linux). Automatically freezes encoding if local `HB_Temp` drops below `3.5 GB` and resumes once `5.0 GB` is available.
- **Dynamic 32-bit RGBA System Tray & Window Status Icon (`render_tray_status_icon`)** with active job counter and state color coding.
- **Combined All-Workers Live Log Stream (`ALL`)** with automatic `[WorkerName]` prefixing.

### Fixed
- **Leak-Proof SQLite Session Management (`QueuePool` expansion to 60 connections):** Wrapped all database sessions in `try ... except ... finally` blocks with automatic rollback.

## [2.10.4] - 2026-11-01
### Added
- **Native Win32 Kernel Copy (`CopyFileExW`) with SMB3 Pipelining:** Replaced Python chunk loops on Windows with native `kernel32.CopyFileExW` and non-blocking progress callbacks for maximum NAS throughput.
- **Output Stream Contract Verification (`verify_output_stream_contract`):** Verifies output audio/subtitle track counts, codecs, languages, and duration via `ffprobe` before uploading to target storage.

### Fixed
- **Binary Blu-ray `.MPLS` `STN_table` Parser (`parse_mpls_stn_table_streams`):** Eliminates track index shifts and duplicate embedded AC3/DTS core tracks during `mkvmerge` Pre-Mux.

## [2.10.3] - 2026-10-28
### Added
- **Smart Disk Space Strategy (`evaluate_disk_space_strategy` with 85 GB 4K reserve) & Post-Processing Rescue (`[RESCUE]`):** Automatically falls back to direct network I/O when local temp space is insufficient and rescues finished encodes into `WAITING_DISK` if space runs out during post-processing.

### Fixed
- **Preserved tail of `HandBrakeCLI` error output (`str(e)[-250:]`)** so the actual failure reason is always visible in tooltips and logs.

## [2.10.2] - 2026-10-24
### Added
- **Real-Time Disk-Based Pre-Mux Progress (`Pre-Mux 1/2` & `Pre-Mux 2/2`):** Measures actual byte growth of extracted `.M2TS` clips and `premux_source.mkv` on disk every second, displaying live `%`, `MB/s`, and `GB / GB`.
- **Expandable 5-Minute CPU & RAM History SVG Graphs** on worker cards in *Monitoring*.
- **Collapsible Expert Settings & GitHub OTA Self-Updater (`os.execv`)** with syntax verification.

### Fixed
- **Smart Retry Counter (`1/3`) with Failure Reason Tooltip:** Worker restarts no longer penalize `attempt_count`.
- **Unified `inputs` and `outputs` directory naming** across Manager and Workers.

## [2.10.1] - 2026-10-19
### Added
- **Dynamic Browser Tab Favicon (`#hb-favicon`):** Renders a live 256×256 canvas badge with remaining job count and status color.
- **Direct `.M2TS` Concatenation Fallback for UHD Blu-ray Pre-Mux:** Automatically merges extracted `.M2TS` clips in playlist order if `mkvmerge` returns exit code `2` on Dolby Vision UHD discs.

### Fixed
- **1:1 Source Audio Track Title Preservation:** Reads original audio track names via `ffprobe` and writes them via `mkvpropedit`, stripping synthetic HandBrake `"Stereo"` / `"Surround"` labels.
- **Fixed `.ISO` Input Bitrate Detection (`parse_mpls_header_info` offsets `pos+14` / `pos+18`)** and enabled SQLite WAL mode.

## [2.10.0] - 2026-10-14
### Added
- **Bidirectional Cluster Language Sync (`CZ` <-> `EN`)** across web UI, Windows/Linux workers, and live logs.
- **16MB Streaming HTTP Relay Mode (`/relay_download` & `/relay_upload`)** for remote workers without direct NAS mounts.
- **Passive UDP Manager Discovery (`UDP 8383`)** via the *Find* button in Windows Worker and `MANAGER_URL=AUTO` on Linux.

## [2.9.3] - 2026-10-08
### Added
- **Live Log Filtering (Search, Errors & Warnings Only, Hide % Progress)** and smart Forced subtitle extraction status (`FORCED_OK`).
- **Automatic Version Synchronizer (`ensure_workers_subdir_and_migrate`)** across all Manager and Worker scripts.

### Fixed
- **Accurate HandBrake Title-to-`.MPLS` Playlist Matching (`--previews 1:0 --scan`)** for multi-title Blu-ray discs.

## [2.9.2] - 2026-10-03
### Fixed
- **Fixed `4K` resolution & duration detection during batch queue imports**, added binary probe caching (`_bin_probe_cache`), deduplicated log progress lines, and enforced `0777` file permissions.

## [2.9.1] - 2026-09-27
### Added
- **Target Storage Protection (`Storage Guard`) with Atomic Upload Reservations & Local Hold (`WAITING_DISK` / `held_job_meta.json`)**.
- **Central *Live Logs* Tab** and modular backend/frontend architecture (`/app/workers/`).

### Fixed
- **Accurate Linux CPU & RAM Telemetry for `staticx` Child Process Trees (`/proc/<pid>/task/*/children`)** and automatic UTF-8 BOM stripping.

## [2.9.0] - 2026-09-21
### Added
- **Shared `worker_core.py` Engine with Immortal Bootstrap Guard** and transactional two-file OTA updates.
- **9-Step System Compilation Checklist & Live Build Console**.

## [2.8.4] - 2026-09-14
### Added
- **Live CPU & RAM Mini-Bars and 4× Supersampled Anti-Aliased Icons in Windows Worker (`worker.pyw`)**.
- **Expandable Changelog Accordion** and HandBrake Preset badges in *Completed* and *Job Detail*.

### Fixed
- **Eliminated synthetic `2500 kb/s` fallback bitrate (`In: Unmeasured`)** and excluded unmeasured jobs from `EncodingStats`.
- **Window-level Drag & Drop `.json` queue import** and locked worker trash button tooltips.

## [2.8.3] - 2026-09-08
### Added
- **Unified Monochrome Vector SVG Icons**, Worker Stop button with two-click confirmation, and dark Windows 11 title bar (`DwmSetWindowAttribute`).

### Fixed
- **Full Windows `7z.exe` + `7z.dll` distribution** for UDF `.ISO` extraction.

## [2.8.2] - 2026-09-02
### Added
- **Native Win32 System Tray Icon (`Shell_NotifyIconW`)**, dark Windows Worker theme, universal `ECO` CPU affinity mode, and laptop sleep prevention.

## [2.8.1] - 2026-08-26
### Added
- **`Manager Engine` Status Badge & Multi-Line Tooltips** in *Monitoring*, plus automatic 2 MB log rotation (`cluster_debug.log`).

### Fixed
- **Eliminated 5-minute Storage Handshake log spam (`handshake_lock`)** and capped TrueHD audio bitrate deduction on Blu-ray `.ISO` images.

## [2.8.0] - 2026-08-19
### Added
- **Unified `/app/binaries/{linux,windows}` & Worker `bin/` Directories**, forced clean binary rebuilds (`binary_generation`), 6-hour upstream version watcher, two-phase `.ISO` Pre-Mux with `CLIPINF/*.clpi` metadata preservation, and torrent-style `#1..N` queue numbering.

## [2.7.0] - 2026-08-11
### Added
- **`Pri:MAX` System Build Task (`SYSTEM_BUILD`)** for automated Linux source compilation (`HandBrakeCLI` + `staticx`) and official Windows binary downloads (`MKVToolNix`, `FFmpeg`, `7-Zip`), plus full `.ISO` Pre-Mux support.

## [2.6.0] - 2026-08-03
### Added
- **Local NVMe `mkvmerge` Pre-Mux (`PREMUX` state)** for `BDMV` folders, bulk worker controls, pure-Python UDF 2.50 `.ISO` playlist reader, and central `mkvmerge` distribution.

## [2.5.0] - 2026-07-26
### Added
- **Complete 1:1 Linux (`libhb`) & Windows (`Task`) HandBrake JSON Translator**, ineffective compression detection (`[VYSSI_BITRATE]_` / `_VYSSI_BITRATE_NEZ_ZDROJ`), and instant source metadata prefill on import.

## [2.4.0] - 2026-07-18
### Added
- **Native Linux HandBrake GUI JSON Support**, live pending binary sync badges, and on-the-fly helper tool downloads during active jobs.

## [2.3.0] - 2026-07-10
### Added
- **Per-Title `.ISO` / `BDMV` Resolution & Bitrate Scanning (`HandBrakeCLI --scan`)**, packet-level subtitle analyzer & deduplicator (`framemd5`), and `--subtitle-forced=` syntax fix.

## [2.2.0] - 2026-07-02
### Added
- **Smart Recursive Path Resolver (`resolve_input_path_smart`)**, universal `inputs`/`outputs` mounts, and bidirectional Storage Handshake (`/api/workers/handshake`).

## [2.1.0] - 2026-06-24
### Added
- **Input/Output Video & Audio Bitrate Measurement**, `mkvpropedit` track statistics tagging, lossless 1:1 LPCM/PCM audio passthrough, and persistent `EncodingStats` analytics table.

## [2.0.0] - 2026-06-15
### Added
- **Decoupled FastAPI + Vue 3 + Tailwind CSS SPA Architecture (`/api/v2/*`)**, structured numeric database columns, automatic history migration, Drag & Drop queue reordering (`SortableJS`), and Job Inspector modal.

## [1.12.5] - 2026-06-06
### Added
- **Plex-Style Live CPU & RAM Telemetry**, central binary distribution, Windows 11 Hybrid CPU Power Manager (`AUTO` / `FULL` / `ECO`), and Linux in-place auto-update (`os.execv`).

## [1.12.0] - 2026-05-28
### Added
- **Permanent Worker Version Stamping**, MD5 duplicate job detector, resilient network copy with seek resume, extended `HandBrakeCLI` error tail logging, and background `ffprobe` resolution cache.

## [1.11.0] - 2026-05-19
### Added
- **Full-Text Queue Search**, chronological Completed history sorting, resolution conversion badges, and GUI toggles for Forced subtitle extraction.

## [1.10.0] - 2026-05-11
### Added
- **Missing Source File Detection (`ERR_SOURCE_MISSING`)**, SD resolution classification (`480p` / `576p`), automated empty subtitle cleanup, strict 4K FIFO reservation, and built-in Changelog viewer.

## [1.9.0] - 2026-05-02
### Added
- **Local NVMe Staging Mode** with format filters (`Never`, `ISO Only`, `ISO & BDMV`, `All Formats`) and automatic OTA worker script updates.

## [1.8.0] - 2026-04-23
### Added
- **Automatic `ASS/SSA -> SRT` Subtitle Conversion** and `/watch_dir` folder watchdog for automatic `queue*.json` imports.

## [1.5.0] - 2026-04-14
### Added
- **Multi-Slot Worker Execution**, resolution capability routing (`1080p` vs. `4K`), and persistent SQLite database via SQLAlchemy.

## [1.0.0] - 2026-04-04
### Added
- **Initial Release of HB Cluster Manager & Multi-Platform Workers (Windows Tkinter GUI & Linux Headless CLI)** with live heartbeat telemetry.