# Security policy

Kitchen Hub displays private household information. It is designed for a trusted home LAN, not the public internet.

## Deployment boundary

- The server defaults to `127.0.0.1`.
- Use `--bind 0.0.0.0` only when another device on your private LAN must connect.
- The request filter accepts only loopback, RFC1918, link-local and IPv6 private source addresses.
- The source-address filter is not authentication. A proxy or tunnel can make an external request appear local.
- Never port-forward the service or put it behind an unauthenticated reverse proxy, public tunnel or public DNS route.
- Treat every device on the permitted LAN/VLAN as able to read `data.json`.

Use an OS firewall or network ACL to restrict port 8787 to the intended private subnet. Put guest and untrusted IoT devices on a separate VLAN where practical.

## Secrets and household identifiers

Keep these only on the host and never commit them:

- `config.json`, `members.json`, `.env*`, and a real `school_dates.json`.
- Runtime `data/`, `logs/`, backups and screenshots of the real display.
- Home address, postcode, coordinates, station identifiers and school details.
- Council property identifiers such as a UPRN.
- Calendar account identifiers, private ICS URLs and real event exports.
- Rail, TfL or other API credentials.
- Chromecast UUIDs, serial numbers, MAC addresses and private hostnames.
- Webhooks, bot tokens, cookies, certificates and private keys.

Store Rail Data Marketplace and TfL keys in environment variables or local files outside the repository. The example config contains only file paths and placeholders. The application does not intentionally serve configuration, logs or caches.

## Before publishing a fork

1. Inspect every branch, tag, release and commit—not only the working tree.
2. Remove live screenshots, exports, logs, backups and local configuration.
3. Run Gitleaks and a manual search for names, domains, paths, IP addresses, postcodes, property IDs and device IDs.
4. Check image metadata and commit author email addresses.
5. If a real secret was ever committed, rewrite the affected history and rotate the secret before publishing.

The repository CI repeats synthetic fixture tests and secret scanning, but automation cannot prove that household data is absent.

## Reporting a vulnerability

Do not open a public issue containing a real address, credential, calendar entry or device identifier. Use GitHub's private vulnerability reporting feature when available, or contact the repository owner privately. Include a minimal synthetic reproduction.
