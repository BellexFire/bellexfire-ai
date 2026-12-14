# Setting up BellexFire.ai on your own server

These steps match what runs on the BellexFire.ai server. Replace every `<PLACEHOLDER>` with your own value. Never paste secret values into chat, email or a shared document.

## What you need

- A Linux server running Ubuntu 24.04 with at least 4 CPU cores and 8 GB of memory. A graphics card is not required, but answers are slow without one.
- A domain name, `<YOUR_DOMAIN>`, pointed at the server.
- An account with a transactional email service, used to send sign-in links. You need an API key (`<EMAIL_API_KEY>`) and a sender address (`<SENDER_ADDRESS>`).
- About 10 GB of free disk space for the two default models.

## What gets installed

| Part | What it does |
|---|---|
| nginx | Web server. It serves the public pages and passes app requests to gunicorn. |
| Let's Encrypt (certbot) | Free HTTPS certificate. |
| Python 3.12 + Flask + gunicorn | The workspace app, run by systemd. No Docker. |
| SQLite | One database file for accounts, conversations and documents. |
| Ollama | Runs the open models on the same server, listening only on 127.0.0.1. |
| Models | `qwen3:1.7b` and `granite3.3:2b` by default. |
| A systemd timer | Sends queued emails every 2 minutes. |

## Steps

1. **Update the server and open only web and SSH ports.**
   ```
   sudo apt update && sudo apt upgrade -y
   sudo apt install -y nginx python3-venv sqlite3 rsync certbot python3-certbot-nginx
   sudo ufw allow 22/tcp && sudo ufw allow 80/tcp && sudo ufw allow 443/tcp && sudo ufw enable
   ```
2. **Get the code** into a folder you own, for example `/home/<SERVER_USER>/bxf-sandbox-src`. Open `scripts/install.sh` and set `APP_USER` (your Linux user) and `DOMAIN` at the top. The installer stops until both are set.
3. **Create the settings file** `/etc/bxf-sandbox.env` from `deploy/bxf-sandbox.env.example`, owned by root, mode 600:
   ```
   SANDBOX_SECRET_KEY=<LONG_RANDOM_STRING>
   SANDBOX_DATABASE=/var/lib/bxf-sandbox/sandbox.db
   SANDBOX_ORIGIN=https://<YOUR_DOMAIN>
   SANDBOX_RP_ID=<YOUR_DOMAIN>
   SANDBOX_RP_ORIGINS=https://<YOUR_DOMAIN>
   SANDBOX_ORG_NAME=<YOUR_ORGANIZATION_NAME>
   SANDBOX_DAILY_MESSAGES=40
   SANDBOX_CONTEXT_TOKENS=4096
   SANDBOX_OLLAMA_URL=http://127.0.0.1:11434
   SANDBOX_BREVO_KEY=<EMAIL_API_KEY>
   SANDBOX_MAIL_FROM=<SENDER_ADDRESS>
   SANDBOX_SUPPORT_TO=<ADDRESS_FOR_SIGNUP_ALERTS>
   SANDBOX_CONTACT_EMAIL=<PUBLIC_CONTACT_ADDRESS>
   ```
   Make the secret key with `python3 -c 'import secrets; print(secrets.token_urlsafe(48))'`. If the file doesn't exist yet, the installer creates it with a fresh secret key and stops so you can fill in the rest.
4. **Get an HTTPS certificate** for `<YOUR_DOMAIN>` with certbot.
5. **Run the installer:** `sudo bash scripts/install.sh`. It does the following:
   - backs up any earlier install and the database
   - copies the code to `/var/www/bxf-sandbox`, owned so the web user can run it but not change it
   - fetches the two self-hosted fonts and builds the Python environment
   - installs Ollama, limited to 2.5 GB of memory, 2 CPU cores and one model at a time, and pulls the two models
   - installs and starts the app and the mail timer, and loads a sample handbook
   - tests the nginx configuration before reloading it
6. **Make yourself the operator.** Sign up on the site, click the emailed link, then run:
   ```
   sudo bash scripts/add_operator.sh <YOUR_EMAIL> operator
   ```
   Operators approve new accounts on `/internal/people` and manage the document library.
7. **Check it:**
   ```
   systemctl is-active bxf-sandbox-app ollama
   curl -s -o /dev/null -w "%{http_code}\n" https://<YOUR_DOMAIN>/login
   ```

## Updating

Pull the new code into your source folder and run `sudo bash scripts/install.sh` again. Ollama is restarted only when its settings change, and the app reloads gracefully, so answers that are still being written can finish.

## Backups

The installer backs up before each run. It doesn't back up the database on a schedule. Set up your own backup of `/var/lib/bxf-sandbox/sandbox.db`, for example with `sqlite3 ... ".backup <FILE>"` from a nightly timer.
