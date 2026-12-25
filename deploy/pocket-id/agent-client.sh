#!/usr/bin/env bash
# shellcheck disable=SC1091,SC2154 # lib.sh, sourced below, sets work, domain and op
# agent-client.sh: register a Pocket ID client for an agent (a program, not a person).
#
# The agent swaps the client's secret for a short-lived token (OAuth client credentials) and
# calls an app's /api/v1 with it; the gateway checks the token. The client has no callback,
# so nobody can sign in through it. ID and secret go to the 1Password item <client-id>
# (vault OP_VAULT) as CLIENT_ID and CLIENT_SECRET. The secret goes file -> curl --data @file and
# file -> jq --rawfile -> 1Password: never argv, never stdout.
#
# Usage: agent-client.sh <client-id>            (name it agent-<who>, e.g. agent-studio)
#        agent-client.sh --delete <client-id>   (Pocket ID client only; the item is left)
# Rerunning rotates the secret.
set -o errexit -o nounset -o pipefail

. "$(dirname "$0")/lib.sh"

if [ "${1:-}" = --delete ]; then
	api DELETE "/admin/clients/${2:?client id}" >/dev/null
	echo "client $2 deleted"
	exit 0
fi

id=${1:?usage: agent-client.sh <client-id>}
vault=${OP_VAULT:?set OP_VAULT to the 1Password vault the secret is stored in}
case $id in agent-*) ;; *)
	echo "client id must start with agent-" >&2
	exit 2
	;;
esac

# Group-restricted with no group allowed: no person can use it even if a callback were added.
jq -n --arg id "$id" '{
  id: $id, name: $id, callbackURLs: [], logoutCallbackURLs: [],
  isPublic: false, pkceEnabled: false, skipConsent: true, isGroupRestricted: true,
  requiresReauthentication: false, requiresPushedAuthorizationRequests: false,
  deviceCodeEnabled: false, credentials: {}, hasLogo: false, hasDarkLogo: false
}' >"$work/client.json"
if api GET "/admin/clients/$id" >/dev/null 2>&1; then
	api PUT "/admin/clients/$id" "$work/client.json" >/dev/null
	echo "client $id updated"
else
	api POST /admin/clients "$work/client.json" >/dev/null
	echo "client $id created"
fi
# an update keeps the groups a client had, so say none: a client once given a tier loses it
jq -n '{userGroupIds: []}' >"$work/groups.json"
api PUT "/admin/clients/$id/allowed-user-groups" "$work/groups.json" >/dev/null

old=$(api GET "/admin/clients/$id/secrets" | jq -r '(.data? // .)[]?.id')
openssl rand -base64 48 | tr -d '/+=\n' | head -c 48 >"$work/secret"
jq -n --rawfile s "$work/secret" '{secret: $s}' >"$work/secret.json"
api POST "/admin/clients/$id/secrets" "$work/secret.json" >/dev/null

if json=$("$op" item get "$id" --vault "$vault" --format json 2>/dev/null); then
	jq --arg t "$id" --rawfile v "$work/secret" '
    def put($l; $ty; $val): if any(.fields[]; .label == $l)
      then (.fields[] | select(.label == $l)) |= (.value = $val | .type = $ty)
      else .fields += [{"label": $l, "type": $ty, "value": $val}] end;
    put("CLIENT_ID"; "STRING"; $t) | put("CLIENT_SECRET"; "CONCEALED"; $v)' \
		<(printf %s "$json") | "$op" item edit "$id" --vault "$vault" >/dev/null
	unset json
else
	jq -n --arg t "$id" --rawfile v "$work/secret" '{
    title: $t, category: "API_CREDENTIAL",
    fields: [{label: "CLIENT_ID", type: "STRING", value: $t},
             {label: "CLIENT_SECRET", type: "CONCEALED", value: $v}]
  }' >"$work/item.json"
	"$op" item create --vault "$vault" --template "$work/item.json" >/dev/null
fi
"$op" item get "$id" --vault "$vault" --fields label=CLIENT_SECRET --reveal --format json | jq -j .value >"$work/back"
cmp -s "$work/secret" "$work/back" || {
	echo "1Password readback does not match; old Pocket ID secrets left in place" >&2
	exit 1
}
echo "stored $vault/$id/CLIENT_SECRET ($(wc -c <"$work/secret" | tr -d ' ') chars), readback matches"

echo "next: list $id where the gateway checks tokens; no app accepts it until its ID is listed there"
echo "listing it in a place that apps share makes every one of those apps accept it, not just one"
# shellcheck disable=SC2086 # one word per secret id
drop_secrets "$id" $old
