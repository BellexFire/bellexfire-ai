# BellexFire.ai

BellexFire.ai is a private AI workspace for nonprofits. Staff can draft, summarize and ask questions of their own documents, and every document answer shows the passage it came from. The AI models are open source and run on the same server as the workspace, so nothing is sent to an outside AI company to produce an answer. Sign-in has no password: people get an emailed one-time link and can add a passkey. It is built so a small nonprofit can run its own copy on a rented server, without depending on BellexFire.

This repository contains the full app and everything needed to install it:

- `app/`: the workspace (Flask), with its templates
- `static/`: the public pages, styles and scripts
- `schema/`: the database tables
- `scripts/`: the installer, `add_operator.sh`, the nightly backup and the sample-document loader
- `deploy/`: the nginx, systemd and Ollama settings, and `bxf-sandbox.env.example`
- `sample/`: a made-up employee handbook for the demo
- `tests/`: the security tests
- `docs/setup.md`: step-by-step setup

Licensed under the GNU AGPL 3.0.

## Status

This is a working prototype, not a finished product.

## What you need

The BellexFire.ai prototype runs on a rented server with 4 CPU cores, 8 GB of memory and a 160 GB disk, with no graphics card. A server that size costs about $48 a month at DigitalOcean's list price (Basic droplet, December 2026). Answers are slower without a graphics card.

## Maintainer

Julie Pyle, BellexFire Agency, Waco, Texas. Contact: bellexfire at bellexfireagency dot com
