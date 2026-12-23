# Mac stats for Crate's status card

Crate runs inside OrbStack's Linux VM, so it can't see the Mac's own memory, swap or the LaCie. `crate-host-stats.sh`
writes them to `crate/data/host-stats.json` every minute; Crate reads that file (as `/data/host-stats.json`) for the
status card in Settings, and holds off starting downloads while the Mac is critically short of memory.

It only reads (`sysctl`, `memory_pressure`, `top`, `df`, `docker stats`), takes about 3 seconds, and runs at low
priority.

Install (once):

    cp ~/docker/crate/host/com.paulholmes.crate-host-stats.plist ~/Library/LaunchAgents/
    launchctl load ~/Library/LaunchAgents/com.paulholmes.crate-host-stats.plist

Remove:

    launchctl unload ~/Library/LaunchAgents/com.paulholmes.crate-host-stats.plist
    rm ~/Library/LaunchAgents/com.paulholmes.crate-host-stats.plist

Without it, the card still shows Soulseek, the drives and Plex, and says the Mac's figures aren't being reported.
