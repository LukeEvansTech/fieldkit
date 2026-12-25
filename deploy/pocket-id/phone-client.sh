#!/usr/bin/env bash
# shellcheck disable=SC1091,SC2154 # lib.sh, sourced below, sets work, domain and op
# phone-client.sh: register a public (no secret, PKCE) Pocket ID client for a phone app.
#
# Usage: phone-client.sh <client-id> <infra|personal|household> <callback-url>...
#        phone-client.sh --delete <client-id>
# Rerunning updates the client. Prints the callbacks Pocket ID stored, so a rejected or
# rewritten custom-scheme callback shows up here and not later in the app.
set -o errexit -o nounset -o pipefail

. "$(dirname "$0")/lib.sh"

if [ "${1:-}" = --delete ]; then
	api DELETE "/admin/clients/${2:?client id}" >/dev/null
	echo "client $2 deleted"
	exit 0
fi

id=${1:?usage: phone-client.sh <client-id> <tier> <callback-url>...}
group=${2:?tier}
case $group in infra | personal | household) ;; *)
	echo "tier must be infra, personal or household" >&2
	exit 2
	;;
esac
shift 2
[ $# -ge 1 ] || {
	echo "at least one callback URL" >&2
	exit 2
}

gid=$(group_id "$group")

reauth=false
[ "$group" = infra ] && reauth=true # as onboard.sh: an infra sign-in asks for the passkey
jq -n --arg id "$id" --argjson r "$reauth" '{
  id: $id, name: $id, callbackURLs: $ARGS.positional, logoutCallbackURLs: [],
  isPublic: true, pkceEnabled: true, skipConsent: true, isGroupRestricted: true,
  requiresReauthentication: $r, requiresPushedAuthorizationRequests: false,
  deviceCodeEnabled: false, credentials: {}, hasLogo: false, hasDarkLogo: false
}' --args "$@" >"$work/client.json"
if api GET "/admin/clients/$id" >"$work/before.json" 2>/dev/null; then
	api PUT "/admin/clients/$id" "$work/client.json" >/dev/null
	echo "client $id updated"
else
	api POST /admin/clients "$work/client.json" >/dev/null
	echo "client $id created"
fi
jq -n --arg g "$gid" '{userGroupIds: [$g]}' >"$work/groups.json"
api PUT "/admin/clients/$id/allowed-user-groups" "$work/groups.json" >/dev/null
tier_notice "$id" "$gid"
api GET "/admin/clients/$id" | jq '{id, isPublic, pkceEnabled, callbackURLs, isGroupRestricted, requiresReauthentication, deviceCodeEnabled, groups: [.allowedUserGroups[]?.name]}'
