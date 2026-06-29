"""Milestone 1 smoke test: connect to Proton Mail Bridge over IMAP and list folders.

Run with:  uv run python scripts/check_connection.py

Proves the pipe (Bridge -> IMAP) works before any model or agent code exists.
"""

from imapclient import IMAPClient

from mail_agent.config import load_settings


def main() -> None:
    settings = load_settings()
    print(f"Connecting to {settings.imap_host}:{settings.imap_port} as {settings.imap_username} ...")

    # Bridge uses STARTTLS on the IMAP port with a self-signed cert, so we
    # connect without implicit TLS and upgrade, skipping cert verification
    # (traffic stays on localhost).
    with IMAPClient(settings.imap_host, port=settings.imap_port, ssl=False) as client:
        client.starttls(ssl_context=_insecure_localhost_ctx())
        client.login(settings.imap_username, settings.imap_password)
        print("Login OK.\n")

        print("Folders:")
        for flags, _delim, name in client.list_folders():
            flag_str = ", ".join(f.decode() for f in flags) if flags else ""
            print(f"  - {name}  [{flag_str}]")

        select_info = client.select_folder("INBOX", readonly=True)
        print(f"\nINBOX: {select_info[b'EXISTS']} messages.")


def _insecure_localhost_ctx():
    import ssl

    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


if __name__ == "__main__":
    main()
