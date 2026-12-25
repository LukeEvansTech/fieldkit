#!/usr/bin/env bash
# shellcheck disable=SC1091,SC2154 # lib.sh, sourced below, sets work, domain and op
# onboard.sh: register an app with Pocket ID for the cluster's sign-in component.
#
# Creates the OIDC client (an existing one keeps its settings) whose ID is the app name, with the gateway's callback,
# PKCE on, consent skipped and access limited to one tier group (infra also re-asks for the
# passkey on every sign-in). Then mints a fresh client secret,
# sends it to Pocket ID and stores it in the 1Password item <app>-pocket-id (vault OP_VAULT) as
# POCKET_ID_CLIENT_SECRET, which the component's ExternalSecret reads. The secret goes file ->
# curl --data @file and file -> jq --rawfile -> 1Password: never argv, never stdout.
#
# Usage: onboard.sh <app> <infra|personal|household>   (tiers: README.md)
# Rerunning it rotates the secret: the old one is deleted from Pocket ID once 1Password holds
# the new one, so force-sync the ExternalSecret straight after.
set -o errexit -o nounset -o pipefail

app=${1:?usage: onboard.sh <app> <infra|personal|household>}
group=${2:?usage: onboard.sh <app> <infra|personal|household>}
case $group in infra | personal | household) ;; *)
	echo "tier must be infra, personal or household" >&2
	exit 2
	;;
esac
reauth=false
[ "$group" = infra ] && reauth=true
. "$(dirname "$0")/lib.sh"
vault=${OP_VAULT:?set OP_VAULT to the 1Password vault the secret is stored in}
host="https://$app.$domain"

gid=$(group_id "$group")

jq -n --argjson r "$reauth" --arg id "$app" --arg cb "$host/oauth2/callback" --arg out "$host/" '{
  id: $id, name: $id, callbackURLs: [$cb], logoutCallbackURLs: [$out],
  isPublic: false, pkceEnabled: true, skipConsent: true, isGroupRestricted: true,
  requiresReauthentication: $r, requiresPushedAuthorizationRequests: false,
  deviceCodeEnabled: false, credentials: {}, hasLogo: false, hasDarkLogo: false
}' >"$work/client.json"
if api GET "/admin/clients/$app" >"$work/before.json" 2>/dev/null; then
	# only the tier's flags and deviceCodeEnabled, as a merge patch: callbacks.sh or a person may have changed the rest
	jq -n --argjson r "$reauth" '{requiresReauthentication: $r, isGroupRestricted: true, deviceCodeEnabled: false}' >"$work/patch.json"
	api PATCH "/admin/clients/$app" "$work/patch.json" >/dev/null
	echo "client $app exists; its other settings are kept"
else
	api POST /admin/clients "$work/client.json" >/dev/null
	echo "client $app created"
fi
jq -n --arg g "$gid" '{userGroupIds: [$g]}' >"$work/groups.json"
api PUT "/admin/clients/$app/allowed-user-groups" "$work/groups.json" >/dev/null
echo "client $app limited to group $group"
tier_notice "$app" "$gid"

old=$(api GET "/admin/clients/$app/secrets" | jq -r '(.data? // .)[]?.id')

openssl rand -base64 48 | tr -d '/+=\n' | head -c 48 >"$work/secret"
jq -n --rawfile s "$work/secret" '{secret: $s}' >"$work/secret.json"
api POST "/admin/clients/$app/secrets" "$work/secret.json" >/dev/null

# The gateway secret lives in an item of its own, so it never shares a Login item (whose
# passkeys a template edit would drop) or depends on how the app's own item is titled.
item="$app-pocket-id"
label=POCKET_ID_CLIENT_SECRET
if json=$("$op" item get "$item" --vault "$vault" --format json 2>/dev/null); then
	jq --arg l "$label" --rawfile v "$work/secret" '
    if any(.fields[]; .label == $l)
    then (.fields[] | select(.label == $l)) |= (.value = $v | .type = "CONCEALED")
    else .fields += [{"label": $l, "type": "CONCEALED", "value": $v}]
    end' <(printf %s "$json") | "$op" item edit "$item" --vault "$vault" >/dev/null
	unset json
else
	jq -n --arg t "$item" --arg l "$label" --rawfile v "$work/secret" '{
    title: $t, category: "API_CREDENTIAL",
    fields: [{label: $l, type: "CONCEALED", value: $v}]
  }' >"$work/item.json"
	"$op" item create --vault "$vault" --template "$work/item.json" >/dev/null
fi
"$op" item get "$item" --vault "$vault" --fields "label=$label" --reveal --format json | jq -j .value >"$work/back"
cmp -s "$work/secret" "$work/back" || {
	echo "1Password readback of $label does not match; old Pocket ID secrets left in place" >&2
	exit 1
}
echo "stored $vault/$item/$label ($(wc -c <"$work/secret" | tr -d ' ') chars), readback matches"

echo "next: kubectl -n <namespace> annotate externalsecret $app-pocket-id force-sync=\$(date +%s) --overwrite"
# shellcheck disable=SC2086 # one word per secret id
drop_secrets "$app" $old
