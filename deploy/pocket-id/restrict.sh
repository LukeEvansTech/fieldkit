#!/usr/bin/env bash
# shellcheck disable=SC1091,SC2154 # lib.sh, sourced below, sets work, domain and op
# restrict.sh: limit an existing Pocket ID client to one access tier (README.md).
#
# Usage: restrict.sh <client-id> <infra|personal|household>
# An app with a phone has two clients: run this for <app> and for <app>-ios.
# infra clients also get requiresReauthentication, so each sign-in asks for the passkey.
# deviceCodeEnabled is set to false, as in the scripts that make a client.
set -o errexit -o nounset -o pipefail

client=${1:?usage: restrict.sh <client-id> <tier>}
tier=${2:?usage: restrict.sh <client-id> <tier>}
case $tier in infra | personal | household) ;; *)
	echo "tier must be infra, personal or household" >&2
	exit 2
	;;
esac

. "$(dirname "$0")/lib.sh"

gid=$(group_id "$tier")

reauth=false
[ "$tier" = infra ] && reauth=true
api GET "/admin/clients/$client" >"$work/before.json"
# a merge patch: every field not named keeps its value (a PUT replaces the whole client)
jq -n --argjson r "$reauth" '{requiresReauthentication: $r, isGroupRestricted: true, deviceCodeEnabled: false}' >"$work/client.json"
api PATCH "/admin/clients/$client" "$work/client.json" >/dev/null
jq -n --arg g "$gid" '{userGroupIds: [$g]}' >"$work/groups.json"
api PUT "/admin/clients/$client/allowed-user-groups" "$work/groups.json" >/dev/null
tier_notice "$client" "$gid"
api GET "/admin/clients/$client" | jq -c '{id, name, isGroupRestricted, requiresReauthentication, groups: [.allowedUserGroups[]?.name]}'
