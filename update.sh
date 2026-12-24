#!/bin/sh
# Installs the kit on this server, and later updates it. The same command every time:
#
#     ./update.sh             the newest version
#     ./update.sh v0.4.0      this version, also to go back to it
#
# A copy of the database is made before the program is exchanged. When something fails, the last line says what to do.

WAIT=120        # seconds the new version has to become healthy

say()  { printf '%s\n' "$*"; }
stop() { say "$@" >&2; exit 1; }
column() { docker compose ps --all --format "{{.$1}}" app 2>/dev/null | head -n 1; }      # of the kit's container, empty when there is none

unchanged() {
    git checkout --quiet "$before"
    stop "$1 Nothing was changed."
}

failed() {
    log=$(docker compose logs --no-log-prefix --tail 15 app 2>&1)
    say "" "Version $target does not start. The end of its log:"
    printf '%s\n' "$log" | sed 's/^/  | /'
    say ""
    case $log in
        *"newer than this kit"*)
            say "A newer version has already changed the database. Bring back the copy from before that (bookings made after it are not in it):"
            say "    docker compose stop && docker compose run --rm app python -m bot restore latest && ./update.sh $target" ;;
        *)
            if [ -n "$installed" ] && [ "$installed" != "$target" ]; then
                say "The data is safe. Go back to the version before:"
                say "    ./update.sh $installed"
            else
                say "The data is safe. Correct what the log says, then:"
                say "    ./update.sh $target"
            fi ;;
    esac
    exit 1
}

main() {
    cd "$(dirname "$0")" || exit 1
    command -v git >/dev/null || stop "git is missing. Install it first: apt install git"
    docker compose version >/dev/null 2>&1 || stop "Docker with Compose is missing: https://docs.docker.com/engine/install/"
    docker info >/dev/null 2>&1 || stop "Docker does not answer. Is it started? Without the rights of root: sudo ./update.sh"

    before=$(git rev-parse HEAD) || exit 1
    git fetch --quiet --tags origin || [ -n "$1" ] || stop "The project on GitHub cannot be reached. Nothing was changed."
    target=${1:-$(git tag --list --sort=-version:refname | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | head -n 1)}
    [ -n "$target" ] || stop "There is no published version yet."
    installed=$(column Image); installed=${installed:+v${installed##*:}}

    git checkout --quiet "$target" || stop "Version $target cannot be used. Nothing was changed."
    say "Getting version $target ..."
    if ! docker compose pull --quiet --policy missing app 2>/dev/null; then
        say "The ready image cannot be downloaded. It is built here instead, this takes some minutes."
        docker compose build --quiet app || unchanged "Version $target could not be built."
    fi
    if [ "$(column Health)" = healthy ]; then
        docker compose exec -T app python -m bot backup || unchanged "No copy of the database could be made."
    fi
    if [ -n "$(docker compose ps --all --quiet caddy)" ]; then
        docker compose pull --quiet caddy || say "Caddy could not be updated, the present one goes on."
    fi
    docker compose up --detach --wait --wait-timeout "$WAIT" || failed

    say "" "Version $target is running."
    if [ -z "$installed" ]; then
        say "Now make the link where the doctor sets the password:"
        say "    docker compose exec app python -m bot password-link"
    fi
}

main "$@"; exit       # read to the end before it starts, because an update also exchanges this file
