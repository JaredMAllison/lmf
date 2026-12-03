# SOP reader

## When
Someone wants housemates to read the household procedures (SOPs) in a browser, or asks where the SOPs are.

## Ask if missing
Nothing is required. Optionally: a port (default 7860).

## Command
Run it as described in `SETUP.md` ("Running the CLI"); `<vault>` is this vault's folder.

`python -m household serve --vault <vault> [--host <host>] [--port <port>]`

It starts a read-only web page for the SOPs and keeps running until stopped. It writes nothing except one startup line in `Logs/household.log`. Edits to SOP files show on the next page refresh. To show a full copyable link on each page, set `sop_reader_url` in `household.yaml` (for example `http://gretchen.lan:7860`).

## Report back
The address it printed. Do not leave it running unless the operator asked for that.
