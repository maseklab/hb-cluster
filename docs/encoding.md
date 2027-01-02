# Encoding & features

[← README](../README.md) · [Česky](cs/encoding.md)

## Where jobs come from

**Prepare (beta)** – in the Manager pick films, folders and Blu-ray or DVD discs (folders or `.iso`) from Inputs. The Manager scans them with the same HandBrake as the workers and gives every film a job right away: a preset from the *Which preset when* table (Settings → Prepare), audio and subtitles by your track rules, deinterlacing for interlaced sources and an output name by a template for Plex, Jellyfin, Emby or Kodi. A disc lists its titles like MakeMKV – main film, other cuts, bonuses, episodes of a TV series. Check the jobs marked *Check*, change what you want – for many jobs at once, or one job in the job editor with the options of the HandBrake GUI – and send them to the queue. A TV series goes to the queue as a whole or by seasons, and each season can have its own preset. The row of a season shows the audio and subtitles of its episodes together: a track that is missing somewhere has a count such as *5/6*, and *Different* lists the episodes that are not like the others. A film that was already converted, also from another file or another release, says so and waits for a check, so it is not converted twice by accident. Waiting jobs, imported from HandBrake too, open in the same editor with *Edit* in the queue.

**HandBrake** – HB Cluster does not invent its own encoding settings. You can also prepare jobs in desktop **HandBrake** – one movie at a time with its own preset, RF, crop, filters, audio and subtitle tracks, or a whole folder with one preset – and export the queue as `.json`. Every job keeps exactly those settings.

Import the queue by dropping the `.json` file anywhere on the Manager page, with the **+** button above the queue, or automatically from an optional watch folder (`/watch_dir`). The Manager can find duplicate jobs in the queue and clean them up.

### Preset by the grain of the film

A film full of grain needs the *Analog* preset, a clean digital picture is fine with *Digital*. The year in the name is only a guess: some films from 2013 are full of grain and some from 1995 have almost none. *Prepare* therefore measures it. When a film is loaded, a worker reads five frames at 12 places spread over the whole film and calculates how strong the grain or noise is; the middle value counts, so one unusual scene does not decide. When the result is close to a limit, 12 more places are measured. It takes from a few seconds to a minute and the source is only read. Several films are measured at once: every worker that can help takes up to two, one while it converts.

- The *Preset* column shows the strength, for example *grain 1.5 – medium*. The tooltip says how it was measured and what the year would have chosen. The same label stays with the film in the queue, in *Completed* and in the detail of the job.
- Until a film is measured, its status is *Measuring grain* and its preset *by the grain…*. A job you send to the queue earlier waits for the result and then goes by itself (*Queue once measured*); opening it in the editor cancels that. When measuring makes no progress for 15 minutes, for example because all workers are off, the job goes with the preset by the year and the log says so.
- A preset you picked yourself does not change; the tooltip says what the picture would have chosen.
- When you change the preset of a job or edit anything in it, the first choice in the preset menu is **Recommended**. It brings back the preset by the grain, its RF and the tracks by your rules – in the list, in the job editor, for selected jobs and for a whole season.
- For a TV series, four episodes decide for the whole season.
- A film that cannot be measured, for example an almost black one, keeps the preset by the year.

The five levels are in **Settings → Prepare → Advanced options → Picture type by film grain**. Each has its limit, the picture type and a change of RF that is added to the RF of the preset (x265 and x264). A change applies right away to all jobs in *Prepare* that you have not touched. The same switch turns the measuring off. Instead of *Analog* or *Digital*, a level can be set to **By the year**: a film up to the year in *Analog up to* then gets *Analog* and a newer one *Digital*. Fine grain is set this way from the start, so that as much of it as possible stays in older films.

| Level | Strength | Typical film |
|---|---|---|
| Clean picture | up to 0.5 | animation, computer graphics |
| Fine | up to 1.0 | most films shot digitally |
| Medium | up to 1.8 | most films shot on film |
| Strong | up to 3.0 | older and poorly lit films |
| Very strong | over 3.0 | the coarsest grain, 16 mm film |

The strength is the deviation of the noise in steps of 8-bit brightness, for 4K after scaling to 1080p.

### Estimated size

Under the output name *Prepare* shows about how big the result will be. The Manager learns it from your finished jobs – resolution, preset, RF, bitrate of the source and the grain of the film. *Little saved* means that the result will probably have more than three quarters of the source; the tooltip then says with which RF it would be clearly smaller. The estimate is approximate: eight results out of ten fit into the range in the tooltip. A question mark next to the size means that nothing has been converted with such encoder settings yet – once three films have been, the Manager knows what the settings do.

When you select several films in *Prepare*, the bar at the bottom shows how much space they will take together. The tooltip has the range and the free space in Outputs.

### Try the settings on one place of the film

In the job editor, on the *Dimensions* tab, turn on **Real encode**. A worker encodes five seconds around the frame you see with the current settings of the editor, and the *After encoding* preview then shows the real result instead of just the cropped source. Switch to *100 %* and hold the picture to compare it with the source – you see right away how much grain and detail is left. Below the preview is the bitrate of this place, and the average after you try more of them. *Try all 10 places* goes through them by itself.

You can also convert only a part of the film as a trial (**Range** in the job editor). The source then does not count as converted: *Prepare* keeps the part next to it and adds a new job for the whole film with the same settings.

When you change the RF or the encoder preset, the place is encoded again, and you can go back to values you already tried without waiting. The sample is always encoded by a worker, never by the Manager, also while it converts films (see *Help prepare jobs*).

### How big will the file be

**File size** on the *Video* tab of the job editor measures it on this particular film. A worker encodes 23 short samples from the whole film, including the beginning and the end credits, and the size of the picture of the whole film is calculated from them. Audio and subtitles are added for the tracks the job really keeps – in many films they take up almost half of the file. You see the size, the range it will most likely end up in, and how much of it is picture, audio and subtitles. The range holds for at least eight films out of ten; *More samples* makes it narrower. **Measure size** in the bar below the films selected in *Prepare* measures several of them at once, each on 12 samples.

In the same window you can compare other settings: a lower and a higher RF with one click, another encoder preset or a whole HandBrake preset. Each becomes a row with its size, the difference and the encoding time on the fastest worker, and **Use** takes the settings over into the editor. Measuring goes on after you close the window, runs also while workers convert films, and the results stay saved with the film – *Prepare* then shows the measured size instead of the estimate. When the film is done, the log says how close the prediction was.

**What it does to the picture.** Every sample is also compared with the source. Strong edges and details survive every sensible setting; what encoding smooths first is the faint detail – the fine structure of fabric, skin and backgrounds. It is easy to overlook, above all in dark scenes, until you see it on a large TV. The *Picture* column says how much of it stays in the whole film and how much in dark places. Fine noise is counted too: a film full of it has lower numbers although its real details stay, so compare the rows of one film with each other. For HDR films the column also says on how much of the picture even the fine noise disappears. That noise keeps smooth gradients together; without it banding can show in a sky, smoke or a dark wall, above all on a large TV. A lower RF reduces it. When you compare another encoder preset or other options, the row also says which RF of the current settings its picture is about equal to, so a file that is smaller only because it looks worse does not fool you. There is no number for settings that change the picture on purpose: AV1 presets that remove the grain and let the player add it back, other colors or another frame rate.

### Sample with sound

The ▶ button next to an audio track, next to subtitles and above the preview plays 25 seconds of the film right in the browser. Use it for a quick check of the language, a commentary, forced subtitles or the crop. You can change the place in the film, the audio track and the subtitles below the picture. On a disc, every title in the list of titles has a **Sample**, so you can find out which bonus is which without creating a job.

A worker prepares the sample, or the Manager when there is no worker. The picture is at most 1280×720 and encoded with a fast preset, HDR in standard colors – judge the quality of the result by *Real encode*. Samples are kept in the preview cache, so they play right away the second time.

## Weighted slots

Each worker has a number of **slots**; a job takes slots by its target resolution – **4K = 4**, **1080p = 2**, **SD / 720p = 1**. A 4K-capable worker (4 slots) can therefore run 1× 4K, 2× 1080p, 1× 1080p + 2× SD or 4× SD at once. The Manager hands out jobs by queue order, free slots and the *Prefer 4K* setting, so strong machines get the heavy titles, or by the plan of the [smart queue](#smart-queue). Jobs for a graphics card encoder do not use these slots – see [Graphics card encoding](#graphics-card-encoding-beta).

## Smart queue

Without it, a free worker takes the first job in the queue that it can. A long film then easily ends up on the slowest machine and short films wait behind it. The **smart queue** learns from your finished jobs how fast each worker really is and plans which film goes where and when, so that the whole queue is done as soon as possible – and never later than it would be without the plan. Along the way short films go first, so most of them are done much sooner.

Choose in **Settings → General**:

- **Off** – jobs go out in queue order, as before.
- **Plan only** (default) – jobs still go out in queue order, but the *Queue* tab also shows how the plan would hand them out.
- **On** – workers get jobs by the plan. If the plan cannot be calculated, queue order applies until it can.

Once at least 5 films were finished in the last 7 days, the same page compares both ways on your own films: how long the average film took from adding to done, and how long it would have taken the other way.

When it is on:

- **Every waiting job says** when it starts, on which worker, when it will be done and why. Jobs that start in more than 3 hours show only an approximate time, because the plan can still change. The *Plan* view shows the same as a timeline for each machine.
- **Shorter films go before longer ones**, similar ones keep the queue order. The longer a film waits, the more it counts, so no film waits forever.
- **A worker may stand idle on purpose** although something is waiting: the waiting films will be done sooner on other machines. A Windows computer can then go to sleep.
- **4K goes where it pays off.** The plan decides about it by how fast each worker is, so *Resolution* and *Prefer 4K* on the worker card are not used. On a worker with fewer than 4 slots a 4K film runs alone. A computer with less than 12 GB of memory gets no 4K, and a new worker follows its *Resolution* until it finishes its first encode.
- **No 4K film takes days on a slow computer.** When a 4K encode would take more than 24 hours on a machine and another one can do it faster, the film waits for the faster one. When it would take longer everywhere, the fastest machine gets it. The limit is in *Settings → General → Advanced options* (0 = no limit).
- **The next film is ready in advance.** Near the end of an encode the worker already copies the source of the film that comes next, or joins it with Pre-Mux, and starts encoding it the moment the current one ends – even while that one is still being saved. The worker itself waits for that moment, so two films are never encoded at once because of it. The next film is prepared only when it fits on the worker's disk next to the current one, and it goes back to the queue when the worker is waiting for an update or you turn its job intake off. You can turn this off in *Settings → General → Advanced options*.
- *Slots*, job intake and graphics card slots stay fixed rules.
- **Advice above the plan** – when a computer that sleeps, is switched off or has its job intake off would help a lot, *Plan* says how much sooner everything would be done, and offers to [wake it up](workers.md#waking-a-computer) or to turn its intake on.

**Place in the queue** – the icon on a waiting job, also for several selected jobs – replaces the arrows. The menu shows for every choice when the film would be done:

- **Right now** – the job starts on the computer where it will be done first. Other encodes there are paused and continue afterwards.
- **Next** – the first free place on the computer where it will be done first.
- **Last** – after all others.
- **Done by…** – choose a day and an hour, for a single film or for several at once (a whole season before the weekend). The film gets its turn so that it is done in time, with a small reserve because estimates are never exact; others wait for it only when necessary. When it would not make it next to another encode, it gets the computer for itself. If it cannot be done in time at all, the menu says so in advance and the film goes as soon as possible.
- **Only on… / Not on…** – chosen workers. This applies even when the smart queue is turned off later.

## CPU encoding into `.mkv`

HB Cluster is built for software encoding (**x265, x264, SVT-AV1**) where quality per bit matters most. After HandBrake finishes, an optional post-processing step with FFmpeg / MKVToolNix can:

- **LPCM** – copy the original LPCM audio losslessly.
- **DTS-HD MA & DTS core** – by default keeps tracks exactly as selected in HandBrake (extracting the DTS core when Pre-Mux is enabled); optionally merges duplicate DTS Core + DTS-HD MA pairs of the same language into a single DTS-HD MA track (beta; ~1.3 GB saved per 2h movie, Plex extracts the core on the fly).
- **Clean subtitles** – analyse subtitle packets and drop empty or duplicate tracks.
- **Forced subtitles** – create a separate forced track during encoding and remove it again if it stays empty. Forced subtitles always get the *forced* flag in the MKV – also those that are forced in the source or in a file named `Film.en.forced.srt` – so players turn them on by themselves; HandBrake alone does not write it. The *hearing impaired* (SDH), *original language*, *commentary* and *audio description* flags of a source file are kept the same way.
- **Audio that begins late** – when an audio track starts more than half a second after the picture, the start is filled with silence; Plex cannot transcode a file without it. AC3, E-AC3, FLAC and PCM are filled without loss, AAC and MP3 are encoded again; DTS, TrueHD and Atmos stay as they are, and a language that has no AC3 gets one from the start (*Compatibility Track*). The repair compares the picture and all other tracks with the original; if anything differs, the film is saved unchanged with a note. On by default, see *Advanced options*. It is done by the core of [TrackForge](https://github.com/maseklab/trackforge).
- **Gap inside the audio** – in some films a part of an audio track is missing in the middle: a dub put together from pieces, or a disc made of clips with shorter audio than picture. HandBrake cannot copy such a track without skipping a piece of the film of the same length. The worker therefore leaves it out and adds it from the source after the conversion, unchanged and in its place, so the film stays complete. It recognizes the gap from the track details in the MKV, also after Pre-Mux; in a file without these details it shows during the conversion, which then starts once more. This needs MKV as the output. Straight from a disc without Pre-Mux, for a part of a film that does not begin at its start and for MP4, the job only says that frames are missing and how many.
- **ASS / SSA → SRT** – for players that cannot render ASS and burn it in (e.g. Plex on a TV). *Keep ASS and add SRT* puts SRT first and keeps the original default / forced flags; *Replace* keeps only SRT.
- **MKV statistics** – write exact track statistics into the MKV header (`mkvpropedit`).

**Burned-in subtitles** (*Burn In* ticked in HandBrake) are burned into the picture by default, exactly as in HandBrake; you can keep them as a separate track instead. A job with such subtitles shows a **Burn-in** badge in the queue.

All of this is set in **Settings → Video Processing**. Each page of Settings first shows the options most people need; *Advanced options* under the menu shows the rest, and a page says when one of them differs from the default. The *?* next to an option explains it, *Detailed help* shows all explanations at once.

## Audio and subtitle languages

Jobs prepared in the web interface follow your languages. Choose them in the first-run wizard or any time in **Settings → Prepare** – the only place for the HB Cluster presets (also when you export them to HandBrake) and for your own ones.

- **No language chosen** – all audio tracks and subtitles stay, with the languages in the order of the source.
- **Languages chosen** – they stay in your order, the first one is yours, and tracks without a language come after them. The other languages are left out, or kept at the end. A film that has none of your languages keeps the best audio track of each language it has and waits for a check.
- **Commentaries and audio description** – kept at the end of their language, or left out. They are recognized by the name of the track and, because Blu-ray discs have no names, by the sound too: when a film has more tracks in one language, a worker compares them with the main one at a few places. A commentary is the film turned down with somebody talking over it, an audio description is the same film with an extra voice in quiet places. The track gets a name and the *commentary* or *visually impaired* mark in the MKV, and it is never used as the fallback AC3. The comparison can be turned off in Settings → Prepare.
- **Fallback AC3** – for devices that cannot play TrueHD, DTS-HD MA, LPCM or FLAC: for every language, only for the first one, or off. Until you set it, every language you chose gets one; with no languages chosen only the first language of the film. The track is named *Compatibility Track*; you can change the name in the job editor (*Audio → Name*).

A preset can have its own rules (the cog next to it in *Presets*) – for example Japanese first for anime. When you change its languages or the audio order, HB Cluster asks whether to change the other presets too.

## H.265 or AV1

The HB Cluster presets come in both codecs. *Settings → Prepare → Codec* switches all of them at once. Which preset a film gets is in the *Which preset when* table (*Advanced options*) – every cell can get any other preset, and a job can always use another one.

| | H.265 presets | AV1 presets |
|---|---|---|
| Encoder | x265 10-bit, *slow* | SVT-AV1 10-bit, preset 3 |
| Picture at the preset quality | reference | slightly better |
| File size | reference | about a fifth smaller; for films shot on film it depends on the grain (below) |
| Encoding time | reference | about the same, often shorter |
| Playback | practically every TV and player | newer devices only – for the others the media server has to transcode the film |

The numbers come from measuring short scenes of real films (VMAF NEG, XPSNR and SSIMULACRA2); a particular film can differ a lot in both directions.

**Film grain – two Analog presets.** Grain is random, so it takes most of the space in a film shot on film. AV1 offers two ways:

- ***AV1 … Analog*** (recommended): the encoder removes the grain, stores only a description of it and the player adds it back during playback (*film grain synthesis*). The file is usually half to a third of the H.265 size. The grain looks alike, but it is not the original one and is a bit weaker in 4K films with coarse grain; a player that ignores the description shows the picture smoothed.
- ***AV1 … Analog Original Grain***: the grain is encoded with the picture, so it is the real grain from the film, only slightly softened by the compression. The file is 10 to 20 % smaller than H.265.

For the most faithful grain stay with the H.265 presets – they keep it best of the three.

## Graphics card encoding (beta)

Jobs prepared in HandBrake with a graphics card encoder – **NVIDIA NVENC**, **Intel Quick Sync (QSV)** or **AMD (VCE / VCN)** – run in the cluster as well. Graphics card encoders are many times faster than x265 on the CPU, but at the same file size the picture is usually worse; they suit quick or compatibility encodes more than archiving.

- **Only the exact encoder.** A job goes only to a worker that has tested exactly the encoder from the job. It never switches to another encoder or to the CPU, and CPU jobs below it in the queue are not held up. Every job shows a *CPU*, *NVIDIA*, *Intel* or *AMD* badge; while no worker can take it, a badge says why – *No worker for …* (no worker has tested the encoder) or the worker it waits for and what stops it, e.g. *Work-PC is asleep* or *Desktop has 0 graphics card slots*.
- **Workers test their graphics cards.** Each worker finds its graphics cards and tries every graphics card encoder its HandBrakeCLI offers on a 2-second test video. The **Graphics** part of the worker card (Workers tab) shows the cards and the encoders that work or do not (hover for the reason). The test repeats by itself after a HandBrakeCLI, graphics card or driver change and, on a computer with an Intel card, after you change *Intel QSV Low Power mode* (Quick Sync is tested the same way the jobs run); **Test again** runs it on demand. If HandBrake crashes during the test, the worker tries once more before it marks the encoder as not working. When HandBrake fails with an encoder, the worker gets no jobs for that encoder until it has tested it again – it does so by itself as soon as the card is free (at most 30 minutes; Test again ends the pause right away). A failed copy, save or output check does not pause the encoder, and neither does a job that fails on two workers – then the job is at fault, not the encoder.
- **Exactly like HandBrake.** The job is converted like the HandBrake GUI does it. Two HandBrake preferences are not stored in the exported queue – *decode the source on the graphics card* and *Intel QSV Low Power mode* – so set them in **Settings → Video Processing** (*Advanced options*) the same way as in your HandBrake (both are on by default, as in HandBrake).
- **AMD encoder preset.** Jobs from the HandBrake GUI always have an encoder preset. When a job has none, the worker adds the one HandBrake itself would use – *balanced* for H.264, *quality* for H.265, *high quality* for AV1. The graphics test uses *balanced*, the HandBrake default.
- **Graphics card slots.** Graphics card jobs do not take CPU slots: every graphics card has its own slots, set separately for each card in the *Graphics* part of the worker card (default 1 job per card, 0 = that card takes no jobs). A worker with an NVIDIA and an Intel card can run a job on each card and CPU jobs at the same time. The worker's *Resolution* setting and the 4-slot rule for 4K apply to CPU jobs only – a graphics card job of any resolution can go to any worker that tested its encoder.
- **Monitoring** shows the load of each graphics card next to CPU and RAM (whole card and HB Cluster jobs, 5-minute graph).
- **Where it works now:** Windows workers – NVIDIA, Intel, AMD (AMD tried on one computer so far). Linux workers on x86-64 (beta) – NVIDIA and Intel, when the graphics card is passed to the container (see [Linux worker → Graphics card](workers.md#graphics-card-beta)). AMD on Linux is not supported: HandBrake needs AMF from the proprietary AMD driver. ARM workers encode on the CPU only.

A fast graphics card encoder often waits for the source: HandBrake reads the film from the NAS only as fast as it encodes, so over a slow or distant connection (VPN, another building) the network sets the speed. Use **Copy source to local disk** for such a worker, or check the graphics card load in Monitoring – a nearly idle video encoder means the source is the limit.

## Blu-ray folders and `.iso`

Sources can be single video files, **Blu-ray folders (`BDMV`)** or **`.iso` images**. The worker reads the selected playlist (`.MPLS`). With **Smart Pre-Mux** (beta, off by default) the worker first extracts the selected playlist and its clip info (from an `.iso` with 7-Zip), joins it with `mkvmerge` on its local disk and then encodes the result.

Some releases have an `.iso` with a non-standard file system that neither HandBrake nor 7-Zip can open, although Windows reads it. HB Cluster reads such an image on its own; Prepare marks it *Unpacked before encoding*. The worker first unpacks the selected title from the image into its Temp and then works with it like with a Blu-ray folder, with or without Smart Pre-Mux. It takes a few minutes more and about a quarter more free space in Temp than the film has on the disc (twice as much with Smart Pre-Mux). Only workers from version 2.17.0 take these jobs.

On a UHD Blu-ray, Dolby Vision is in a second video stream. HandBrake does not see it when it converts straight from the disc, so the film gets only HDR10. Smart Pre-Mux joins both streams into one, and HandBrake turns it into Dolby Vision profile 8.1, which every TV with Dolby Vision plays. A disc job converted without Pre-Mux says so on its card.

## HDR and Dolby Vision

After every conversion the worker compares the picture of the finished file with the source and with what HandBrake promised: HDR10, HLG, HDR10+, Dolby Vision, color space and bit depth. The result is in the *Picture* row of the job details.

- **The film is not saved** when HDR turned into SDR, the color space changed or bits were lost, or when a Dolby Vision profile 5 film (no HDR10 base, for example some WEB-DL releases) lost its metadata – it would have wrong colors on every TV. Another worker then gets the job.
- **The film is saved with a label** when it lost Dolby Vision or HDR10+ but its HDR10 is fine, or when HDR was encoded by an encoder that writes only 8 bits (H.264, some graphics cards). Hovering the label says why.
- *Prepare* says *Dolby Vision will be lost* in advance when the source has profile 8.1 without mastering display data – HandBrake leaves Dolby Vision out of such a film and the result is HDR10.
- Only x265 and SVT-AV1 in 10 bits write Dolby Vision and HDR10+. The tool sets from version 2.16.0 keep them on Windows and on Linux.
- *Video → HDR* in the job editor turns off HDR10+, Dolby Vision or both. The HandBrake GUI stores this option in its queue but does not use it when converting, so a job from the HandBrake GUI converts like in the GUI until you change the option in the editor.

## Storage: NAS paths and HTTP relay

- Workers with access to the shared `/inputs` and `/outputs` read the source directly from the NAS, encode on a fast local disk (temp) and upload the finished file.
- A worker without shared folders (e.g. a laptop elsewhere) gets the source and sends the result **through the Manager (HTTP relay)**. There is nothing to turn on: leave its Inputs and Outputs folders empty (Linux: no `/inputs` and `/outputs` volumes). A worker that has its folders set but cannot see them for a minute (NAS share disconnected, a laptop away from home) switches to the transfer through the Manager by itself, and back once the folders are available again. After a network outage the transfer continues where it stopped, and the result is sent in parts, so a reverse proxy that limits the size of a request does not matter. From a Blu-ray or DVD folder such a worker downloads only the chosen title, not the whole disc.
- The card of a worker that cannot see its folders shows *Through the Manager* in orange and says what to check. *Folders unavailable* means that the Manager cannot see them either (NAS off) – the jobs wait until the folders are back.
- Two worker settings decide what uses the worker's local disk: **Output to local disk first** (the finished video is written locally and copied to Outputs at the end; Smart Pre-Mux needs it) and **Copy source to local disk** (*Never*, *ISO only*, *ISO & BDMV*, *All formats* – the whole source is copied before encoding). Jobs on one worker with the same source share one copy: the source is copied only once and the other jobs wait for it. A job that encodes only part of a film (seconds, frames or some chapters) never copies the whole source; HandBrake reads just that part from the shared folder.
- When the local temp disk is too small for a job, the worker reads or writes directly over the network instead.
- **Storage guard** – when the output disk gets below the minimum free space, workers keep finished movies on their own disk (as long as they have at least 25 GB free in temp) and upload them once you free up space. When a worker runs out of space, another one with enough of it takes over its finished films, so the first can keep converting. The copy is checked with SHA-256 before the original is deleted.

## Encoding tools

The Manager distributes **HandBrakeCLI, FFmpeg / FFprobe, MKVToolNix and 7-Zip** to all workers as one **tool set**:

- Tool sets are built from the official sources and tested by GitHub Actions in this repository and published as `tools-…` releases: an archive for Linux x86-64, Linux ARM64 and Windows x64, `tools.json` with the SHA-256 of every file, and the complete source code.
- The Manager downloads only the platforms the cluster uses (its own and the platform of every worker), checks the SHA-256 of the archive and of every file, and hands the tools out to the workers. When a worker of another platform joins, the Manager downloads that platform of the same set; until the worker has the tools, it shows *Waiting for tools*.
- **All workers encode with the same versions:** a worker gets films only with the tools of the set. Neither the worker image nor a Windows worker uses other installed copies of HandBrake or FFmpeg.
- **Which set:** a Manager release uses the set it was tested with. When a newer set has been on GitHub for a few days, a small release that changes only the tool set usually follows (for example 2.15.1), so the `:latest` channel gets new versions of the tools without waiting for the next HB Cluster version. The development channel (`:dev`) follows the newest set on GitHub – automatically, or with a click when *Switch to new tool sets automatically* is off (**Settings → Tools**). Switching interrupts nothing: workers download the new set right away, even while encoding; running encodes finish with the tools they started with (all steps of one film use one set) and new encodes use the new set.
- **Without internet**, upload the archive of each platform manually in **Settings → Tools** (*Advanced options*) (from the `tools-…` release on GitHub); with `tools.json` of the set the Manager verifies it.

## Queue, monitoring and statistics

- Drag & drop ordering, move to top / bottom (with the [smart queue](#smart-queue) on, *Place in the queue* instead), postpone, requeue, cancel – with two-click confirmation for destructive actions.
- **Time estimates** for every waiting job and for the whole queue. They learn from finished jobs: how fast each worker really encoded jobs with the same encoder, encoder preset, filters, resolution and RF (copying and pauses are not counted; jobs slowed down by the network count very little). Hover the ≈ badge to see the worker and how many similar jobs the estimate is based on. Monitoring shows how accurate the estimates have been.
- **Page width** (*Settings → Appearance*): on a large monitor the page can use more of the window or all of it. Workers shown on the side get their own place.
- Live FPS and progress, **live logs** of the Manager and every worker in one timeline (shown in your browser's time zone, kept after a Manager restart).
- **Statistics** that survive clearing the history: total space saved and speed profiles of every worker by resolution, encoder, preset, RF and bitrate.
- A `GET /api/stats` summary (online workers, running / waiting jobs) for dashboards such as Homepage, Homarr or Dashy.
