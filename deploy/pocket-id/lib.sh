#!/usr/bin/env bash
# lib.sh: what every script here shares. Sourced, never run.
#
#   APP_DOMAIN          the domain the apps are served under; Pocket ID is at id.<domain>
#   POCKET_ID_KEY_FILE  a file holding a Pocket ID admin API key
#   OP_VAULT            the 1Password vault a client secret is stored in (onboard, agent-client)
#   OP                  the 1Password command (default: op)
#
# The key goes file -> curl header file, and a body goes file -> curl --data: never argv.

# shellcheck disable=SC2034 # read by the script that sources this
domain=${APP_DOMAIN:?set APP_DOMAIN to the domain the apps are served under}
keyfile=${POCKET_ID_KEY_FILE:?set POCKET_ID_KEY_FILE to a file holding a Pocket ID admin API key}
base="https://id.$domain/api"
# shellcheck disable=SC2034
op=${OP:-op}

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
umask 077
printf 'X-API-KEY: %s\n' "$(cat "$keyfile")" >"$work/h"

api() { # method path [body-file] -> response body on stdout, fails on non-2xx
	local args=(-sS -m 20 -H @"$work/h" -X "$1" -o "$work/out" -w '%{http_code}')
	[ $# -ge 3 ] && args+=(-H 'Content-Type: application/json' --data-binary @"$3")
	local code
	code=$(curl "${args[@]}" "$base$2") || {
		echo "$1 $2 -> no whole answer" >&2
		return 1
	}
	case $code in 2??) cat "$work/out" ;; *)
		echo "$1 $2 -> HTTP $code" >&2 # not the answer's text: it can repeat what was sent
		return 1
		;;
	esac
}

group_id() { # tier name -> its Pocket ID group id, or fails
	local gid
	gid=$(api GET "/admin/user-groups?search=$1" | jq -r --arg g "$1" '[.data[] | select(.name == $g)][0].id // empty')
	[ -n "$gid" ] || {
		echo "no Pocket ID group named $1" >&2
		return 1
	}
	printf %s "$gid"
}

tier_notice() { # client-id group-id -> says on stderr what a change of tier leaves
	# $work/before.json holds the client as it was: empty when this run made it
	[ -s "$work/before.json" ] || return 0
	if jq -e --arg g "$2" '.isGroupRestricted and ([.allowedUserGroups[]?.id] == [$g])' "$work/before.json" >/dev/null; then
		return 0
	fi
	{
		echo "note: the tier of $1 changed. Sign-ins made before this may keep working until they expire."
		echo "To end a person's sign-ins at Pocket ID, for every app: its admin pages, the user, \"Sign out everywhere\"."
		echo "A gateway cookie or an access token already given out may still last until it expires."
	} >&2
}

drop_secrets() { # client-id secret-id... -> deletes each one, fails if any delete failed
	local client=$1 bad=0 s
	shift
	for s in "$@"; do
		if api DELETE "/admin/clients/$client/secrets/$s" >/dev/null; then echo "deleted old secret $s"; else bad=1; fi
	done
	return $bad
}
