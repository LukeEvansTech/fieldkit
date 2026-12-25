# Sign-in clients

Every app sits behind the cluster gateway, which signs people in with Pocket ID. These scripts
register and change an app's Pocket ID client, so no app repository carries its own copy. They
need Pocket ID v3 (its admin API is under `/api/admin`), `curl`, `jq` and `openssl`.

| Script                                           | What it does                                                                                                                                                |
| ------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `onboard.sh <app> <tier>`                        | The web client the gateway uses: callback `/oauth2/callback`, PKCE, one tier. Makes a new client secret and stores it in 1Password; run again to rotate it. |
| `phone-client.sh <app>-ios <tier> <callback>...` | A public PKCE client for a phone app. `--delete <id>` removes it.                                                                                           |
| `agent-client.sh agent-<who>`                    | A client for a program, which swaps its secret for a short-lived token. Nobody can sign in through it. `--delete <id>` removes it.                          |
| `restrict.sh <client> <tier>`                    | Moves an existing client to a tier.                                                                                                                         |
| `callbacks.sh <client> <pkce> <path>...`         | Sets the callbacks of an app that does its own sign-in.                                                                                                     |

A tier is a Pocket ID group that says what its members are trusted with: `infra`, `personal` or
`household`. Every web and phone client is limited to exactly one, and `infra` asks for the
passkey at each sign-in. A program's client is limited to no group at all, so no person can use it.

## Where a program's client is accepted

`agent-client.sh` registers the client and stores its secret. No app accepts the client until its ID
is listed where the gateway checks tokens, which is in the cluster's configuration and not here.
Listing it in a place that apps share makes every one of those apps accept the client. To let a
program call one app only, list its ID in that app's own policy. The script prints a reminder after
each run.

## Changing a tier

An app with a phone has two clients: `<app>`, which the gateway uses, and `<app>-ios`, which the
phone uses. Each has a tier of its own, so run `restrict.sh` for both.

A change of tier does not end the sign-ins made before it. They may keep working until they expire,
and `restrict.sh`, `onboard.sh` and `phone-client.sh` say so on standard error when they move an
existing client to another tier. Pocket ID v3 checks the tier again each time it issues or refreshes
a token. "Sign out everywhere", on a user's page in its admin pages, ends that user's Pocket ID
sessions and revokes their tokens for every app. A gateway cookie or an access token already given
out may still last until it expires.

## Settings

Read from the environment by `lib.sh`:

- `APP_DOMAIN`: the domain the apps are served under. Pocket ID is at `id.<domain>`.
- `POCKET_ID_KEY_FILE`: a file holding a Pocket ID admin API key.
- `OP_VAULT`: the 1Password vault client secrets go in (`onboard.sh` and `agent-client.sh`).
- `OP`: the 1Password command, `op` unless set.

No secret is passed as an argument or printed: the key and each new client secret move between
files. `restrict.sh` and `callbacks.sh` send a merge patch, so a field they do not name keeps its
value.

Every script except `callbacks.sh` sets `deviceCodeEnabled: false` on the client it makes or
changes.
