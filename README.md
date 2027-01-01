# The Plain Daily

A news page for the home network. It reads outlets' public feeds, groups coverage of the same event, and states only
what was said or done and by whom. Every story links to the original articles and shows how each outlet worded it.

- Python 3.9+ standard library only. No database server, no packages to install.
- Runs as your own user with systemd user services. `sudo` is needed only for the optional firewall and linger steps.
- Summaries come from a small program you supply, outside this repository. See "The summarizer".

## How it works

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/workflow-dark.png">
    <img src="docs/workflow-light.png" width="560" alt="The outlets' public feeds go to your Linux box. Collect reads them every 2 hours and drops opinion pieces. At 5:30 AM, Group puts coverage of the same event together and Write lists who said or did what, both using the AI summarizer. Check makes sure quotes and numbers are in the source and no loaded words are used: a statement that fails is retried once, then dropped. Show serves the page to your browser on the home network.">
  </picture>
</p>

Every story links to the original articles. If the summarizer is unavailable, a story shows the outlet's own headline, marked as not rewritten.

## Guesses to check

| Guess | Where to change it |
| --- | --- |
| Edition is written at 5:30 AM Central | `systemd/the-plain-daily-build.timer` |
| Port 8085 | `listen_port` in `config/config.json` |
| Ubuntu or Debian with systemd 244 or newer | See step 1 |
| Box stays on overnight. If it was off, the edition is written after it starts | |

## Install

Impact: adds three user services and one listening port. It changes nothing that already runs on the box.

**1. Check the box first**

```bash
python3 --version                  # needs 3.9 or newer
systemctl --version | head -1      # needs 244 or newer
timedatectl | grep -i "time zone"
ss -ltn | grep ':8085 ' || echo "port 8085 is free"
```

If the port is taken, change `listen_port` after step 2.

**2. Get the code**

```bash
mkdir -p ~/apps && cd ~/apps
git clone https://github.com/flukejb/the-plain-daily.git
cd the-plain-daily
python3 -m unittest                # expect: OK
```

The folder must be `~/apps/the-plain-daily`, because the services use it.

**3. Test the feeds**

```bash
python3 -m plaindaily collect
```

Each feed prints `ok` or `FAIL`. A few failures are fine. They also show on the site's Sources page.

**4. Add the summarizer**

Put your summarizer program at `~/.config/the-plain-daily/summarizer` and make it executable. See "The summarizer" below.

**5. Test a summary, then write the first edition**

```bash
python3 -m plaindaily check       # expect: Summaries OK
python3 -m plaindaily build
```

**6. Start the services**

```bash
mkdir -p ~/.config/systemd/user
cp systemd/* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now the-plain-daily-web.service the-plain-daily-collect.timer the-plain-daily-build.timer
sudo loginctl enable-linger "$USER"          # keeps them running when you are logged out
```

**7. Validate**

```bash
curl -s http://127.0.0.1:8085/healthz        # expect: ok stories=...
systemctl --user list-timers 'the-plain-daily*'
hostname -I                                  # open http://<first address>:8085 on another device
```

If another device cannot connect and `ufw` is active, allow your home subnet only. Replace the subnet with yours:

```bash
sudo ufw status
sudo ufw allow from 192.168.1.0/24 to any port 8085 proto tcp
```

The app also refuses any address outside private ranges. Do not forward this port on your router: there is no login.

## Roll back

```bash
systemctl --user disable --now the-plain-daily-web.service the-plain-daily-collect.timer the-plain-daily-build.timer
rm ~/.config/systemd/user/the-plain-daily-*
systemctl --user daemon-reload
rm -r ~/.config/the-plain-daily                # the summarizer and its sign-in
sudo ufw delete allow from 192.168.1.0/24 to any port 8085 proto tcp    # only if you added it
sudo loginctl disable-linger "$USER"         # only if nothing else needs it
```

Then delete `~/apps/the-plain-daily`.

## If something is wrong

| What you see | Check |
| --- | --- |
| Page does not load | `systemctl --user status the-plain-daily-web`, then the firewall |
| "Not rewritten yet" on stories | `journalctl --user -u the-plain-daily-build -n 40`. Usually an expired sign-in or a usage limit. It retries every 20 minutes, up to 4 times |
| An old edition | `systemctl --user list-timers`, then `systemctl --user start the-plain-daily-build` |
| A section is thin | The Sources page shows which feeds failed |

## Change the sources

Edit `config/sources.json`, then run `python3 -m plaindaily collect` and `systemctl --user restart the-plain-daily-web`.
A mistake in the file is reported and nothing is changed. Opinion pieces are dropped by web address, title and tag.

- To add a state, add feeds with `"category": "local"` and its two-letter `"state"`. The state picker appears by itself
  once two states have feeds.
- `headline_only` sources are linked when another outlet covers the event, never summarized.
- `kind` of `primary` or `statements` marks press releases. They can only be shown as what the issuer said.

## How neutral wording is enforced

1. The rules are in `plaindaily/summarize.py`: only what the articles state, who said it, no judging words.
2. Each statement is then checked by code. Quotes must appear word for word in the source, digits must appear in the
   source, and words in `config/loaded_words.txt` are not allowed outside a quote.
3. A statement that fails is sent back once, then dropped.

These checks do not prove that a paraphrase is right. The original links are there for that. Only feed text is used, and
article pages are never downloaded, so a story can be no more detailed than its feeds.

## Photos

Each story can show one photo, taken from the feeds of the outlets that covered it and credited to that outlet. No stock or
generated pictures are added. The app saves a copy in `data/images` while it builds the edition, so your browser only ever
contacts this site, and deletes it when no saved edition uses it. Some outlets put no photos in their feeds or refuse to
serve them to apps, so some stories have none. To turn photos off, set `"images": false` in `config/config.json`.

## The summarizer

`summary_command` in `config/config.json` names a program. For each request the app runs it once:

- It gets one JSON object on stdin: `system` (the instructions), `user` (the articles) and `schema` (the JSON Schema for
  the answer).
- It prints the answer as JSON on stdout.
- If it fails, it exits non-zero with the reason on stderr. The app keeps finished stories and retries later.

It handles its own sign-in, so no key or token belongs in this repository. Feed text comes from outside, so give the
model no tools and no file access. Expect one request to match stories, then one for every 8 stories.

Set `"summarizer": "none"` to turn summaries off. Stories then show the outlets' own headlines, marked as such.
