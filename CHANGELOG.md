# Changelog
All notable changes to HB Cluster (HB Manager and HB Workers) are documented in this file. The format is based on Keep a Changelog and the project uses Semantic Versioning.

## [2.20.0] - Unreleased
### Added
- **Preset by the grain of the film:** *Prepare* measures how strong the grain or noise of a film is and picks *Analog* or *Digital* by it instead of guessing from the year. The limits of five levels, the picture type and a change of RF for each can be edited in Settings → Prepare → Advanced options; a level can also leave the choice to the year – fine grain does so from the start, so that it stays in older films. A preset you picked yourself does not change, and a job sent to the queue before its film is measured waits for the result and goes by itself. When you try something else, *Recommended* at the top of the preset menu brings the job back – also for a whole season or several selected jobs.
- **Estimated size of the result** in *Prepare* and in the job editor, learned from your finished jobs and from the grain of the film. When little would be saved, it says so in advance and with which RF the file would be clearly smaller.
- **Commentary and audio description recognized by sound:** tracks on Blu-ray discs have no names, so a director's commentary looked like any other audio track. *Prepare* now compares the sound of further tracks of a language with its main one and recognizes a commentary and an audio description for the blind. The rule for commentaries in Settings → Prepare then applies to them too, the track gets its name and the finished MKV carries a flag that players know. Can be turned off.
- **Done by a chosen time:** *Place in the queue* can now take a deadline – pick a day and an hour for one film or for several at once, and the smart queue gives them their turn so that they are done in time. Other films wait only when necessary. When it cannot be done in time, the menu says so in advance.
- **Films that are not complete yet:** a file, an ISO image or a disc folder that is still being copied is recognized from what it says about its own size. Its job waits in the queue and starts by itself once the source is complete, and *Prepare* scans it again. When a download or a copy was not finished, the card says how much is missing and you can still convert it. Such a film used to end where the file ended, without an error.
- **Full Outputs no longer stops a fast worker:** when finished films wait for free space and a worker is running out of its own, another worker with enough space takes them over and the first one keeps converting. The copy is verified by its checksum before the original is deleted, and the film still counts for the worker that converted it.
- **AVX-512 where it helps:** x265 does not use these instructions by itself, although some processors, such as AMD Ryzen 9000, encode about 6 % faster with them. The speed test of a worker now tries them and turns them on when they are faster – the picture and the size stay exactly the same. The test also measures graphics cards and suggests how many encodes at once pay off on each.
- **Real encode in the preview of the job editor:** a worker encodes a few seconds around the frame you see with the current settings, so you can compare the real result with the source at 100 % and try another RF before you convert the whole film. It also shows the bitrate of the place.
- **Size of the finished file before you convert:** *File size* on the *Video* tab of the job editor measures it on short samples from the whole film and adds the audio and subtitles the job keeps, with the range it will most likely end up in. Other RF values, encoder presets or whole HandBrake presets can be compared in one table with their size and encoding time, and taken over with one click. The results stay saved with the film. With several films selected in *Prepare*, the bar shows how much space they will take together and can measure them all.
- **What the settings do to the picture:** *File size* also compares every sample with the source and says how much of its faint detail stays – the fine structure of fabric, skin and backgrounds, which encoding smooths first – and how much of it in dark places. Next to the size and the encoding time you can see what a lower RF really gives, and which RF another encoder preset is about equal to. For HDR films it also says when even the fine noise disappears, so that banding could show in smooth gradients on a large TV.
- **Sample with sound:** ▶ next to an audio track, subtitles or the preview plays 25 seconds of the film in the browser, so you can check the language, a commentary, forced subtitles or the crop before you convert. Every title of a disc can be played too, to find out which bonus is which.
- **Warning before Dolby Vision is lost:** a film whose Dolby Vision (profile 8.1 or 10.1) has no data about the mastering display would be converted without it – HandBrake leaves it out. *Prepare* says so in advance.
- **Try it on a piece first:** after converting only a part of a film the source no longer counts as converted. *Prepare* keeps the part next to it and adds a new job for the whole film with the settings you tried.
- **Tracks of a whole season at a glance:** the row of a season in *Prepare* shows which audio and subtitles its episodes will have. A track that is not in every episode says in how many it is, and the episodes that differ are listed below it – for example the one without your language or with the tracks in another order. The same applies to a disc with episodes.
- **Unraid, TrueNAS and other NAS systems:** finished films can belong to your user instead of root, so you can rename and delete them over the network – set `PUID`, `PGID` and `UMASK` as with other containers. New are templates for Unraid and steps for TrueNAS, see [NAS](docs/nas.md). They have not been tried on real servers yet – please write in Issues how it went.

### Changed
- **Without a password, the web opens only under your own names:** a website could have its name pointed at an address in your home network and then control a Manager without sign-in, including the sign-in to your shared folder. The Manager now answers a browser only under an IP address, a local name and the names you allow. **If you use a domain without sign-in,** open the Manager once by its IP address and press *Allow* in *Settings → Security*, or set `HB_ALLOWED_NAMES`. Nothing changes for workers, scripts and dashboards. With sign-in the name does not matter, only *No sign-in from the home network* follows the same rule.
- **Grain of the film stays visible** also in the queue, in *Completed* and for films already sent from *Prepare*: how strong it is, and in the tooltip how it was measured and what the year would have chosen.
- **Time estimates and the smart queue** know the grain of the film too: a grainy film takes longer to encode. They also learn what your own encoder options do, and the estimated size says when nothing has been converted with such settings yet.
- **Cleaning up the list in *Prepare*:** choose whether to take off converted sources, missing sources, or both. Files are never touched.
- **You can see that *Prepare* is working:** a line at the top says which film is being loaded or measured, on which worker, and how many are waiting. Rows being worked on have a progress bar over their whole width and waiting ones are dimmed. A film whose grain is still being measured says so instead of *Ready*, and its button sends it to the queue once the preset is chosen.
- **The web interface opens about twice as fast**, most noticeably on phones: the queue is shown first and *Completed* loads afterwards in the background. Pages are prepared when the image is built instead of in the browser each time, and the browser keeps them until the next update – opening the page again downloads only the data, tens of kilobytes instead of a megabyte.
- **No gaps between films:** with the smart queue on, a worker copies the next film already near the end of the current encode – or joins it with Pre-Mux – and starts encoding it the moment the current one ends, while that one is still being saved. The worker itself waits for that moment, so two films are never encoded at once because of it. You can turn it off in Settings → General → Advanced options.
- **Page width:** on a large monitor the page can use more of the window or all of it (Settings → Appearance), so long names in *Prepare* do not wrap and more jobs fit on the screen. Workers shown on the side get their own place. Without a change everything looks as before.
- **Adding jobs:** the large button above the queue is now a plain **+** that offers *Prepare* and importing a `.json` file. An empty queue shows both ways right away.
- **Long lists stay fast:** with hundreds of jobs in the queue or films in *Prepare* the page draws only the part you can see and adds more as you scroll. With 300 jobs it refreshes four times faster, which is most noticeable on phones.
- **Workers without shared folders download less:** from a Blu-ray or DVD folder they get only the chosen title of the disc instead of the whole disc – an episode of a series takes a fraction of the time.
- **Narrower windows and tablets:** all tabs including Settings fit into the header; the bar had to be scrolled sideways before.
- **AC3 track for older players:** an AC3 track that turns out to be a commentary no longer counts as one, so the film gets a real AC3 track.
- **Help is behind “?” everywhere:** what a setting or a button does is now explained by the “?” next to it – also on worker cards, in the selection bar of *Prepare*, in the job editor and when choosing sources, where it used to be hidden in tooltips that phones cannot show. Tooltips only add details that do not fit on the screen, and on a phone a tap on such a label shows them.

### Fixed
- **Smart queue:** when a film was waiting that none of the workers could take by their own settings – typically 4K – the plan stopped changing, and a worker that was switched on later stayed without work.
- **Smaller fixes:** after an interrupted conversion of a worker that writes straight to Outputs, a piece of audio no longer stays next to the film. A canceled job stops right away also while its subtitles or audio are being finished.

## [2.19.0] - 2027-01-01
### Added
- **Smart queue:** the Manager learns from finished jobs how fast each worker is and plans which film goes where and when, so the whole queue is done sooner – never later than without it – and most films much sooner. After the update it only shows the plan and compares both ways on your own films; turn it on in Settings → General. While it is on, it also decides where 4K goes (*Resolution* and *Prefer 4K* of the workers are not used), and a 4K film waits for a faster machine rather than being encoded for more than 24 hours on a slow one.
- **Start and end of every waiting job:** each one says where and when it starts, when it will be done and why. *Plan* shows the same as a timeline for each computer, and how much sooner everything would be done with one that sleeps or is switched off.
- **Place in the queue:** one icon instead of the arrows, also for several selected jobs – *Right now* (other encodes on that machine are paused and continue afterwards), *Next*, *Last*, and *Only on* or *Not on* chosen workers. The menu shows when the film would be done with each choice.
- **Waking computers:** a computer that sleeps or is switched off can be woken up from the Manager over the network (Wake on LAN).
- **Speed test of a worker:** a new worker measures its speed for about two minutes before its first film and gets its slots and resolution set by it. Workers you already have can be tested from their card, which then offers the suggested settings.
- **Color themes:** dark, light, OLED black, graphite and high contrast (Settings → Appearance), also on the sign-in page and in the window of Windows workers. A single browser can have its own – for example OLED black only on the phone.
- **TV series and films you already converted in *Prepare*:** a whole show or one season goes to the queue at once, and each season can have its own preset. A film you already converted is recognized also when it comes from another release and is marked *Check*. The window for choosing sources stays open after adding and marks what is already added, queued or converted.
- **Preview over the whole screen** in the job editor: the source and the result with arrows between the frames and a 100 % view, on phones too.
- **Hours of the NIGHT power mode** can be set for each worker.

### Changed
- **One color, one meaning:** green is running or done, cyan is copying, Pre-Mux and saving, orange is paused or needs attention, red is an error, blue is waiting in the queue, and purple is used only for updates.
- **More accurate time estimates:** they learn from the whole cluster at once – resolution, preset, bitrate of the source, the speed of each worker and how much it slows down with more conversions at a time – and count copying, Pre-Mux and saving by what the worker really does.
- **First start of a Windows worker:** it looks like the worker window, finds and checks the address of the Manager by itself, and lets you try again when a download fails.
- **A postponed job keeps its place:** *Back to queue* returns it where it was, not to the beginning of the queue.

### Fixed
- **Films with a gap inside the audio stay complete:** when a part of a copied audio track is missing in the middle – a dub put together from pieces, or a disc whose clips have shorter audio than picture – HandBrake skipped a piece of the film of the same length, without any error. The worker now recognizes such a track and adds it from the source afterwards, so the picture stays whole. *Prepare* shows the gap in advance.
- **LPCM 1:1 and DTS core play smoothly:** in films with subtitles this audio could end up at the end of the file instead of next to its picture, so players stuttered or stayed silent, mostly over the network.
- **Blu-ray discs that Pre-Mux could not join:** a disc with a silent logo before the film is now joined correctly. When the clips of a film have different picture or audio formats, *Prepare* says *without Pre-Mux* in advance and the worker converts straight from the disc, without unpacking it for nothing.
- **Workers that write straight to Outputs:** when the network failed just as the finished film was being saved, the film was lost and had to be converted again. It is now kept and saved as soon as the folder is back, and a film that failed the final check is no longer saved as finished.
- **NAS or network outage during a conversion:** the job goes back to the queue and waits for its source. It no longer counts as a failed conversion and does not switch off the encoder of the graphics card.
- **A film shorter than its source is marked:** when a source is not complete, for example after an unfinished download, HandBrake ends without any error where the file ends. The finished job now says how much is missing and why, so you can check it before you delete the source.
- **Converting a finished job again** over HTTP transfer saves the new film under its own name and leaves the earlier one alone.
- **Presets:** one that does not keep the aspect ratio can be used again, and a preset saved from a job no longer turns on BM3D denoising or drops HDR10+ and Dolby Vision.
- **Smaller fixes:** `Start_Worker.bat` can download Python again on a computer that does not have it, Blu-ray `.iso` images made by some programs no longer end with *Headers Error*, *Edit selected* applies Yadif *Skip Spatial Check* and AMD *High quality*, Atmos in E-AC3 that begins late stays untouched, two notices at once in the header no longer cover the name *HB Manager*, a paused conversion in *Monitoring* says *Paused*, and the Windows worker window opens right away after hours near the clock.

## [2.18.0] - 2026-12-30
### Added
- **Audio that begins late plays in Plex too:** in some films the audio starts only after several seconds, and Plex cannot transcode such a file. After the conversion the worker fills the start with silence – AC3, E-AC3, FLAC and PCM without loss; DTS, TrueHD and Atmos stay untouched and get an AC3 track from the start next to them. Other films are not changed (Settings → Video processing, *Advanced options*).
- **Warning about uneven automatic crop:** when HandBrake crops much more on one side than on the opposite one, *Prepare* marks the film *Check*. Burned-in subtitles or a logo in the black bar can confuse the detection.

### Changed
- **Faster start of tools on Linux:** HandBrakeCLI and MKVToolNix in the new tool set start in a fraction of a second instead of one to two, so scans and short steps finish sooner.
- **Convert again leaves nothing behind:** closing the job editor without a change no longer leaves a new job in *Prepare*; after a change it asks whether to keep it.
- **Slow NAS:** workers block the Manager database less, and when it has to wait, the log says why – a slow disk, memory moved to swap, or the action that holds the database.

### Fixed
- **Leftovers of stopped conversions on Linux:** a stopped conversion, scan or container could leave about 75 MB in `/tmp`, and a scan over its time limit kept running. Tools now end completely and older leftovers are removed.
- **Finished film on a stuck disk:** when writing track details into the finished MKV does not complete, the film is converted again instead of being saved damaged.

## [2.17.0] - 2026-12-28
### Added
- **HandBrake 1.12:** the tool set moves to HandBrake 1.12.0 (x265 4.4, SVT-AV1 4.3.1). Queues and presets from HandBrake 1.12 keep all their new options – BM3D and Deband filters, audio filters per track, 3.0, 4.0 and quad mixdowns, NVENC H.264 10-bit and Intel QSV VP9 – and a job that needs HandBrake 1.12 waits for a worker that has it.
- **New options in the job editor:** *Filters* offers BM3D denoise and Deband (also in *Edit selected* for many jobs), every converted audio track has its own filters such as loudness normalization, dialogue enhance and a compressor, and the mixdown menu lists only what the codec and the source track can really make.
- **Blu-ray `.iso` images that nothing else opens:** some releases use a non-standard file system that neither HandBrake nor 7-Zip can read. HB Cluster reads their titles, languages and Dolby Vision on its own, and the worker unpacks the film before encoding. Use *Read again* on such a source you added earlier.
- **Track flags from the source:** *hearing impaired* (SDH), *original language*, *commentary* and *audio description* flags of a source file are written into the result, so players choose the right track by themselves.
- **Log history:** *Live logs* go back up to 30 days (now, 24 hours, 7 or 30 days), and the details of a job have its own *Job log* – everything the Manager and the worker wrote about that film, also after it is done.
- **NAS warnings:** a bar tells you when the NAS disk stops answering and when the volume with Inputs or Outputs is almost full (Settings → Storage & Network).

### Changed
- **Simpler Settings:** every page shows the options most people need, and *Advanced options* under the menu shows the rest – a page says when a hidden option differs from the default. Explanations are behind the *?* next to an option, or all at once with *Detailed help*.
- **HB Cluster presets for H.265 look the same as before:** the new x265 changed what *slow* and *slower* mean, so these presets now carry the original values, and prepared and waiting jobs that use them are updated too. Your own presets and jobs from the HandBrake GUI are left as they are and follow the new x265: at the same RF expect a slightly different size and picture.
- **Windows worker window:** *Folders from the Manager* fills in the folders set in the Manager again, and *Find* searches every network of the computer, so a VPN no longer hides the Manager.

### Fixed
- **Frames lost when the graphics card decodes the source:** with some sources (seen with 4K H.265 and Intel Quick Sync) the card skipped a large part of the frames while HandBrake reported success, and the film stuttered. The worker now checks every encode, encodes such a film again with decoding on the processor and remembers it for that format. Films encoded this way with an older version are worth checking.
- **Manager on a slow or almost full NAS:** the web interface keeps answering and workers no longer lose the Manager when the disk cannot keep up, and the backup before an update runs in the background with progress.
- **Hundreds of jobs in Prepare:** changing the preset, RF or track rules of a whole series and sending it to the queue takes seconds instead of minutes and shows its progress; before, it could end with *The action failed* although it was done.
- **DTS-HD MA that starts later in the film:** the worker took such a track for plain DTS, so after Pre-Mux it could be missing and the film was encoded a second time directly from the disc, or a good film was marked *Differs from the plan*.
- **Wrong subtitles or audio after Pre-Mux:** some discs carry hidden tracks that the playlist does not list. With them the worker could take a track of another language – Arabic subtitles instead of the second Czech ones – and the check after the encode did not notice. Tracks are now matched by their number on the disc, and the check knows all common languages.
- **Filters from exported queues:** deinterlace, denoise, sharpen and other filters are no longer lost in queues from HandBrake 1.12 on Windows, from the Linux GUI and in queues exported for the CLI.
- ***Completed* with a thousand jobs** and Prepare after a Manager restart open right away.
- **Smaller fixes:** the completion time in *Completed* is in your time zone (it was shown in UTC), a space typed in the output name of the job editor no longer disappears, waiting Blu-ray jobs show the right source size and bitrate, the bin in *Prepare* also removes single selected jobs of a film, a clean address bar, moving the 100 % preview in the job editor with the mouse, and a bottom bar on phones that no longer jumps in Chrome.

## [2.16.0] - 2026-12-21
### Added
- **Prepare tab (beta):** pick films, folders and Blu-ray or DVD discs (folders or ISO) in Inputs, and the Manager shows what they contain – titles, audio and subtitle tracks, HDR and Dolby Vision, bitrate – from the same HandBrake scan as the HandBrake GUI. Every film gets its job right away (preset, track rules, output name) with a state that says what to do next – *Check*, *Ready*, *In queue*, *Converting*, *Converted* – and you can search, filter, sort, change many jobs at once and send them to the queue without exporting anything from HandBrake.
- **Job editor (beta):** the tabs of the HandBrake GUI – title and range, Dimensions with previews of the source and the result, Filters, Video, Audio, Subtitles, Chapters – with a *Summary* of what you get and the HandBrakeCLI command the worker will run. The same editor changes waiting, stopped and failed jobs in the queue (jobs imported from the HandBrake GUI included; a stopped job stays stopped until you requeue it) and opens a finished job as a new one.
- **Disc titles like MakeMKV:** every title of a Blu-ray or DVD has a checkbox and a label – main film, other cuts, language versions, *Play all*, bonuses, duplicates – and each ticked title is a job. Several cuts get an edition in their names, bonuses go into the film's folder for Plex, Jellyfin, Emby or Kodi, and a disc with episodes is recognized as a TV series and saved as `Name (Year)/Season 01/Name (Year) - S01E01`.
- **Presets (beta):** HB Cluster presets for 4K, 1080p and SD in *Analog* and *Digital*, also in AV1 (SVT-AV1 10-bit), where *Analog* lets the player add the film grain back and the file is usually a half to a third of the H.265 size. A *Which preset when* table picks the preset by resolution and picture type, and your own presets are imported from HandBrake and exported back.
- **Your languages and track rules:** the first-run wizard asks which audio and subtitle languages to keep, and Settings → Prepare holds the rules in one place – order of tracks, commentaries, forced subtitles, and a fallback AC3 (*Compatibility Track*) for every language whose best track does not play everywhere. Interlaced sources (1080i, DVDs) are deinterlaced with Bwdif automatically.
- **Workers help prepare jobs:** HandBrake scans and previews of new sources run on the workers, never at the expense of an encode, and the Manager helps with larger batches; each scan goes to whoever finishes it first.
- **Workers without shared folders:** a worker with empty Inputs and Outputs (a laptop away from the NAS, a Linux container without volumes) works through the Manager by itself, and a worker that cannot see its folders switches over and back automatically. Transfers resume after an outage and are sent in parts, so reverse proxies such as Cloudflare no longer break them.
- **Picture check after every conversion:** the worker compares the finished file with the source – HDR10, HLG, HDR10+, Dolby Vision, colors and bit depth. A file with wrong colors or fewer bits is not saved and the job goes to another worker, and *Job details* shows the planned picture, audio and subtitles next to what the finished file really has.
- **Encoding details in the output MKV:** global tags with the preset, encoder settings, filters, HandBrake version and date, readable with ffprobe – only technical values, never a name or a computer.

### Changed
- **Tool sets with Dolby Vision:** HandBrakeCLI for Linux now keeps Dolby Vision and FFmpeg reads AV1 sources; every tool set is tested with Dolby Vision and HDR10+ samples before it is published. A worker with an older HandBrakeCLI stops a Dolby Vision film in the first seconds and leaves it to a worker that keeps it, instead of dropping Dolby Vision silently.
- **New Windows worker window:** it looks like the web interface – *Jobs* with one card per job, *Settings* and *Log* – with a bar that says when something needs you, and it opens fully drawn at any display scaling.
- **Shutting down, sleep and quitting a worker:** the worker tells the Manager before the computer shuts down or goes to sleep, before you quit it and when its container stops. Its jobs go back to the queue right away without counting a failed attempt, and a finished film not saved yet waits for the worker (*Waiting for Worker*, not a full-disk warning) and is saved after the next start.
- **One look across the web interface:** the same buttons, labels, tables and windows on every tab and on phones (fonts included with the Manager), Prepare as the first tab, one selection bar, short labels with the full explanation on hover, job cards named after the output with their tracks, and Settings that save every option right away with short help.
- **Workers and the Manager:** workers no longer show an alarm while the Manager updates itself, a worker finds the Manager behind a reverse proxy or at a new address by itself, and with worker approval on a worker acts only under its own name.

### Removed
- ***Browse* in Add worker → Linux:** it listed folders of the Manager container, not of the new worker's computer; type the paths instead.

### Fixed
- **Audio and subtitles of the result:** LPCM from Blu-ray is kept 1:1, forced subtitles get the forced flag so players turn them on by themselves, stereo sources get a stereo AC3, two burned-in subtitle tracks no longer confuse the output check, and subtitle files with a comma in the path no longer stop the conversion.
- **Blu-ray:** Pre-Mux joins titles made of clips with different formats, ISOs with tiny clips and Linux folders with lowercase names instead of converting straight from the disc, and keeps Dolby Vision of UHD discs. The worker checks that its HandBrake has the job's playlist under the job's title number instead of encoding a different title, and a picture size set by hand and chapter names from the queue are kept.
- **Storage and transfers:** a Windows worker no longer shows Outputs as *HTTP RELAY* every 6 hours, a worker that mounts the share under another account sees Outputs, a Manager restart while saving no longer leaves a second copy, and reserved Windows names (`CON`, `NUL`…) in output names get an underscore.
- **Prepare:** the source picker keeps working while the NAS reads a folder slowly (a spinner with seconds, *Up one level* always works, *Try again*), an ISO that 7-Zip cannot open is read by HandBrake as a single file, a damaged or incomplete file gets a plain message, and deleting your own preset gives its jobs the preset from the table.
- **Smaller fixes:** time estimates of AV1 jobs, a worker keeps its computer awake only for jobs it can take, Blu-ray file names in upper case on Linux, a calm logo right after the Manager starts, faster Prepare and Live logs with hundreds of items, layouts in narrow windows and on phones, a locked database while saving, the countdown on the login page, Czech texts, and more reliable builds on GitHub.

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