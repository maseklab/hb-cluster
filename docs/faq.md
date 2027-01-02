# FAQ & troubleshooting

[← README](../README.md) · [Česky](cs/faq.md)

**A worker shows as offline.**
Check that the worker can reach the Manager address (`MANAGER_URL` for Linux, the address in the Windows worker window) and that port **8383** is not blocked by a firewall. Look at the worker log – **Live Logs** in the Manager, `docker logs <container>` for a Linux worker, or the log in the Windows worker window.

**A new worker does not get any jobs.**
If sign-in is on (worker approval goes with it), it waits for you – see the orange notice in the header or the top of the **Workers** tab. For the first few minutes it may be measuring its speed – its card says so ([speed test](workers.md#speed-test-and-suggested-settings)). Also check that its **job intake** is on and that it has free slots. *Folders unavailable* on its card means that the worker cannot reach its Inputs and Outputs folders – see the next question.

**A worker stands idle although jobs are waiting.**
With the [smart queue](encoding.md#smart-queue) on, this can be on purpose – the worker card says *Idle on purpose* and the waiting films will be done sooner on other machines. Otherwise check *Resolution* and the slots on its card, and whether the jobs are not set to *Only on…* another worker.

**A Windows worker cannot access the NAS folders.**
Enter the SMB account in **Settings → Storage & Network** (*Set / Change SMB Account → Save & test*, or *Test SMB & Save Paths*). Folders are UNC paths, e.g. `\\nas\video\inputs` (a missing `\\` at the start is added automatically). A worker that cannot see its folders for a minute works through the Manager in the meantime, just more slowly – the card shows *Through the Manager* in orange. When the computer has no access to the NAS at all, clear both folders in the worker window (**Settings → Connection**, *Save and check*) and the worker stops looking for them.

**I cannot rename or delete finished films over the network.**
The worker runs in its container as root, so on a computer that also holds *Outputs* the films belong to root. Give the worker and the Manager the variables `PUID`, `PGID` and `UMASK` – see [NAS → Who owns the finished films](nas.md#who-owns-the-finished-films).

**My own network drives on the same NAS stop working (Windows error 85 or 1219).**
Windows allows only one sign-in per server name. If you have drives mapped to the NAS (for example `Z:` → `\\nas\video`) and the worker signs in to the same server with the SMB account from the Manager, one of the two connections gets refused. Use a different name for the same NAS in each place: give HB Cluster the IP address (`\\192.168.1.10\video\inputs`) and keep the server name (`\\nas\...`) for your mapped drives, or the other way round. Windows treats them as two separate servers. The Windows worker does this on its own: when it finds your mapped drives to the same NAS name with a different account, it connects under another name of the NAS (the IP address, or the NAS name found in the network) and says so in its log.

**Windows SmartScreen warns about `HBWorker.exe`.**
The package from **your Manager** (*+ Add Worker*) is signed by your Manager's self-signed certificate. Because that certificate is not in Windows' Trusted Root store by default, Windows SmartScreen may still warn on a `.zip` downloaded via a browser (*More info → Run anyway*, or right-click the `.zip` → *Properties → Unblock* before extracting). The one-line `cmd` install avoids the browser download warning automatically; optionally you can import `app\maseklab_codesign.cer` into Windows' Trusted Root / Trusted Publishers store.

**Settings → Security says the Manager does not see real device addresses.**
The Manager runs in a bridge network on a system that hides client addresses behind the Docker gateway. Run it with `network_mode: host` – see [Security](security.md#access-from-outside--recommended-setup).

**An update is "still being prepared".**
The new Manager version is published but the worker image of the same version is not yet. The Manager offers the update once both exist; nothing is needed from you.

**I forgot the web password.**
Create an empty file `reset_admin_password` in the Manager's `/data` folder and wait 10 seconds – sign-in turns off.

**Instead of the web I see “This name is not known here”.**
Without a password the Manager answers a browser only under its IP address, a name from your network and the names you allow – it keeps out foreign websites. Open it once as `http://<server IP>:8383` and press **Allow** next to the name in **Settings → Security**, or turn on web sign-in. Details: [Security](security.md#protection-against-other-websites).

**What do the colors mean?**
The same in the web interface and in the window of a Windows worker: **green** running, done or online · **cyan** files on the move (copying, Pre-Mux, saving) · **orange** paused or needs your attention · **red** error · **blue** waiting in the queue, selection and buttons · **indigo** a sleeping worker, or a finished film waiting for one that is switched off · **purple** updates · gray just information. The color themes in **Settings → Appearance** change the background, never the meaning.

**Does it run on a Raspberry Pi?**
Yes, in beta: the Manager and the Linux worker run on 64-bit ARM (Raspberry Pi 4 / 5 with a 64-bit system, ARM NAS). See [ARM (beta)](workers.md#arm-arm64--beta). When the first ARM worker joins, the Manager downloads the ARM tools (a minute or two); until then the worker shows *Waiting for tools*.

**Where are the logs?**
In the **Live Logs** tab (Manager and all workers, in your browser's time zone). On disk: `cluster_manager.log` and `cluster_workers.log` in the Manager's `/data`, `worker.log` in a Linux worker's `/data`, `app\cluster_debug.log` in a Windows worker's folder. The Manager writes its log in UTC unless you set `TZ` for its container.

**A graphics card job waits with "No worker for …" (or with a worker's name).**
*No worker for …* means no worker has tested that encoder. A badge with a worker's name tells you what stops that worker – it is asleep, offline, has job intake off, has 0 slots for that card, its encoder is paused after an error, or it is waiting to update – a worker finishes its running jobs and updates before it takes another one (hover the badge for details). Only a worker that has tested exactly that encoder gets the job. Check the **Graphics** part of the worker card (Workers tab): is the encoder green, are the slots of that card above 0 and is the worker's job intake on? A Linux worker cannot encode on a graphics card yet. After a driver update use **Test again**.

**A graphics card job is not much faster than expected.**
HandBrake reads the source only as fast as it encodes. Over a slow or distant connection (VPN, another building) the network is the limit, not the graphics card – a nearly idle video encoder in Monitoring shows it. Turn on **Copy source to local disk** for such a worker.

**Can I use it without a NAS?**
Yes. Workers without shared folders, and workers that cannot see theirs, get the source and send the result through the Manager (HTTP relay) – nothing has to be turned on. To keep a laptop from downloading films over a slow connection, switch off *Job intake* on it.

**How do I show HB Cluster on my Homepage dashboard?**
Add a service with Homepage's `customapi` widget. It reads `GET /api/stats` of the Manager – only the numbers of online workers and jobs, readable without sign-in (see the next question). Replace `<manager>` with the address of your Manager:

```yaml
- HB Cluster:
    icon: https://cdn.jsdelivr.net/gh/maseklab/hb-cluster@main/docs/brand/icons/hb-cluster.svg
    href: http://<manager>:8383
    description: Distributed HandBrake encoding
    widget:
      type: customapi
      url: http://<manager>:8383/api/stats
      mappings:
        - field: online_workers
          label: Workers online
        - field: running_jobs
          label: Running
        - field: waiting_jobs
          label: In queue
```

More fields: `total_active` (running and waiting jobs together), `jobs_4k` and `jobs_1080p` (how many of them are 4K / below 4K).

The icon comes from this repository. [docs/brand/icons](brand/icons/) has four variants, each as SVG and as PNG 512 × 512: `hb-cluster` (color, for dark backgrounds), `hb-cluster-on-light` (color, for light backgrounds), `hb-cluster-white` and `hb-cluster-black`. To keep the dashboard independent of the internet, copy the file into Homepage's icons folder (mounted at `/app/public/icons`) and use `icon: /icons/hb-cluster.svg`.

**My Homepage / Homarr widget stopped working after enabling sign-in.**
`GET /api/stats` is readable without sign-in unless you turned off *Status summary for dashboards without sign-in* in **Settings → Security**.

**A worker says "Other Manager – accepting nothing".**
The worker is bound to a different Manager ID than the Manager now answering at its address (for example after reinstalling the Manager with an empty `/data`). If this Manager is the right one, re-bind the worker – see [Workers stay with their Manager](security.md#workers-stay-with-their-manager).

**Can I add a film that is still being copied or downloaded?**
Yes. HB Cluster can tell that the source is not complete yet: the job waits in the queue and starts by itself, and *Prepare* scans the film again once it is complete. When the copy stopped halfway, the job card says how much is missing and offers *Convert anyway*. This works for MKV, MP4, ISO images and Blu-ray and DVD folders.

**Can I delete the source when a film is done?**
The worker checks every finished film: its length, audio and subtitle tracks, picture, and frames that were skipped. An orange label on the job in *Completed* tells you what to look at first – for example *Shorter by 12 min* when the source was not downloaded completely. HB Cluster itself never deletes or changes anything in Inputs.

**A finished file has `[ID 1234]` in its name.**
A file of the same name already existed in Outputs. HB Cluster never overwrites an existing file, so the new one got the job ID in its name; the real name is in the log and in **Completed**.

**How do I restore the database from a backup?**
The Manager keeps daily backups (last 7) and backups made before each update (last 3) in `/data/backup` – also downloadable in **Settings → About & Updates → Database backups**. To restore: stop the Manager container, delete `cluster.db`, `cluster.db-wal` and `cluster.db-shm` in `/data`, copy the chosen backup there as `cluster.db` and start the Manager again.
