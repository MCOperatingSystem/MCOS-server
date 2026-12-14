# MC OS Server

Run Minecraft Java servers on your own computer, without editing files. Free, and made
to be simple: you pick a name and a Minecraft version, and everything else has a good
default. More settings are in ☰ → Advanced mode.

- **Make a server** in about a minute: Vanilla, Paper (plugins), Fabric, NeoForge or Quilt
  (mods), any version. Several servers can exist and run at the same time.
- **Java is handled for you**: when the computer has no Java of the version Minecraft
  wants, MC OS Server downloads Eclipse Temurin for it into its own folder.
- **Mods and plugins** from Modrinth, only ones that fit the server's kind and version;
  required ones (like Fabric API) come along. Update all in one click.
- **Players**: who's online (kick, ban, make admin), allowed players (whitelist), admins,
  bans. Works while the server is off too.
- **Backups**: automatic (every hour / 6 hours / day / week, only when the world changed),
  or by hand. Restoring first backs up the world as it is, so it can be undone.
- **Settings** as normal fields (game mode, difficulty, PvP, …); every
  `server.properties` setting, memory, port and Java options in Advanced mode.
- **Console** with the server's log and commands.
- **Processor and memory use**, players online.
- **Play with friends over the internet** with [playit.gg](https://playit.gg) (free, no
  router settings), on by default for new servers: you only sign in to playit.gg in a
  window of the app; MC OS Server links the computer, makes the Minecraft Java tunnel for
  each server through playit.gg's API, and shows the address. **Use my own address**
  (e.g. play.example.com): sign in to Cloudflare in a window of the app (it fills in
  Cloudflare's token page with DNS-edit and zone-read rights only and picks the token up
  by itself), pick your domain, and the app adds the SRV record to the playit.gg address
  and port. The records to add by hand are shown too. The token is kept in
  `~/.local/share/mcos-server/cloudflare.json` (readable only by you).

Servers keep running when the window is closed (and while you play).

## Where things are

| What | Where |
| --- | --- |
| Servers | `~/.local/share/mcos-server/servers/ID/` (the server's own files, and `mcos-server.json`) |
| Backups | `~/.local/share/mcos-server/backups/ID/*.zip` |
| Downloaded Java | `~/.local/share/mcos-server/java/` |
| playit.gg agent and its key | `~/.local/share/mcos-server/playit/` |

A server runs as the systemd user service `mcos-server@ID`, automatic backups as the timer
`mcos-server-backup@ID`, and playit.gg as `mcos-server-playit`. Nothing needs root.

The server MC OS used to have built in (`~/.local/share/mcos/server`) is moved in as
"My server" the first time the app opens.

## Command line

```
mcos-server                 the window
mcos-server --fullscreen    the window, fullscreen (MC OS's Minecraft session)
mcos-server --run ID        start server ID in the foreground (what the service runs)
mcos-server --backup ID     an automatic backup of server ID
```

## Packages and releases

Every merge to `main` builds a `.rpm` (MC OS, Fedora), `.deb` (Debian, Ubuntu) and Arch
`.pkg.tar.zst` and publishes them as a new release (`.github/workflows/build.yml`); the
MCOS Store installs it from there. Needs Python 3, PyQt6 and PyQt6-WebEngine (for the
playit.gg sign-in window; without it the sign-in page opens in the web browser).

The app's icon is the theme's `network-server` icon until it has its own.

The MCOS Store's "Build from source" (advanced mode) builds the newest code with
`mcos-build.json` and `packaging/mcos-build.sh`, the same steps as CI.

## License

GPL-3.0-or-later.
