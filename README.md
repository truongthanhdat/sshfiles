# SSH Files

Browse a remote folder from your laptop, preview files, and upload into the folder you have open. SSH Files runs on Linux with Python 3.11 or later.

## Install on the remote machine

From a checkout of this project, install into a virtual environment and start the server.

```sh
python3 -m venv ~/.venvs/sshfiles
. ~/.venvs/sshfiles/bin/activate
python -m pip install .
sshfiles /path/to/folder
```

On subsequent runs, activate the virtual environment again or invoke `~/.venvs/sshfiles/bin/sshfiles` directly. The command prints the sign-in token for the current run.

## Open it from your laptop

Run this in a laptop terminal and leave it open while you browse.

```sh
ssh -N -L 127.0.0.1:8765:127.0.0.1:8765 user@host
```

Visit [http://127.0.0.1:8765](http://127.0.0.1:8765) and paste the token from the remote terminal. If the remote port is busy, start `sshfiles /path/to/folder --port 9876` and change the last port in the forwarding command. If the local port is busy, change the first port and use that port in your browser.

## Browse and upload

- Click a filename for a preview. Source code has syntax highlighting and line numbers. Markdown and JSON have dedicated rendered or formatted views and a source view. Text previews support UTF-8 files up to 1 MiB.
- Images open on the file page. JPEG, PNG, GIF, WebP, BMP, and AVIF are supported. MP4 and WebM play and seek with the browser’s native controls when their codecs are supported. Use **Download** to open any file locally.
- Select up to 100 files totaling 100 MiB in the upload form. Uploads go into the open folder using the server account’s permissions. The page reports each saved file, skipped conflict, or error.
- Symbolic links appear in the listing as inactive entries. To browse a linked directory as your root, pass the link itself to `sshfiles` when starting the server.

Run the tests with `python -m unittest discover -s tests` after installation.
