#!/usr/bin/env bash
# shellcheck disable=SC1091,SC2154 # lib.sh, sourced below, sets work, domain and op
# callbacks.sh: set an existing Pocket ID client's callback URLs and PKCE, keeping everything else.
#
# For an app that does its own OIDC (README.md): its callback differs from the
# gateway's /oauth2/callback, and some apps (filebrowser) cannot do PKCE.
#
# Usage: callbacks.sh <client-id> <pkce:true|false> <path>...   e.g. callbacks.sh termix true /plugin-api/sso/callback
# Paths are relative to https://<client-id>.<domain>.
set -o errexit -o nounset -o pipefail

client=${1:?usage: callbacks.sh <client-id> <true|false> <path>...}
pkce=${2:?usage: callbacks.sh <client-id> <true|false> <path>...}
shift 2
[ $# -ge 1 ] || {
	echo "give at least one callback path" >&2
	exit 2
}
case $pkce in true | false) ;; *)
	echo "pkce must be true or false" >&2
	exit 2
	;;
esac

. "$(dirname "$0")/lib.sh"
host="https://$client.$domain"

urls=$(printf '%s\n' "$@" | jq -R --arg h "$host" '$h + .' | jq -s .)
# a merge patch: every field not named keeps its value (a PUT replaces the whole client)
jq -n --argjson u "$urls" --argjson p "$pkce" '{callbackURLs: $u, pkceEnabled: $p}' >"$work/client.json"
api PATCH "/admin/clients/$client" "$work/client.json" >/dev/null
api GET "/admin/clients/$client" | jq -c --arg d "$domain" '{id, pkceEnabled, isGroupRestricted, requiresReauthentication,
  callbackURLs: [.callbackURLs[] | sub($d; "<domain>")], groups: [.allowedUserGroups[]?.name]}'
