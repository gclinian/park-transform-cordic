#!/usr/bin/env bash
# Source this file (bash) to put the course EDA tools on PATH:  source env.sh
#
# Nothing site-specific is hard-coded here.  Tool roots and license servers are
# imported from the site's own csh setup scripts under $CAD_ROOT/<vendor>/CIC/.
# On another machine either export the variables below yourself before sourcing
# this file, or point CAD_ROOT at an installation with the same layout.
#
#   VCS_HOME            Synopsys VCS root            (simulation)
#   SYN_HOME            Synopsys Design Compiler root (synthesis)
#   XCELIUM_HOME        Cadence Xcelium root          (optional cross-check simulator)
#   ICC_HOME            Synopsys IC Compiler root     (place and route, pnr/)
#   PT_HOME             Synopsys PrimeTime root       (post-route static timing, pnr/)
#   ICC2_HOME, INNOVUS_HOME  IC Compiler II and Innovus roots, only for the tool-choice
#                       probes of pnr/probe_flow.py (not put on PATH)
#   SAED32_ROOT         SAED 32/28 nm EDK root        (standard-cell library)
#   LM_LICENSE_FILE / SNPSLMD_LICENSE_FILE / CDS_LIC_FILE   license servers
#
# License servers that do not answer are dropped from the lists (see
# _park_prune_licenses below).

: "${CAD_ROOT:=/usr/cad}"

_park_import_csh() {
    # Import selected variables produced by a vendor csh setup script.
    local f="$1"
    [ -r "$f" ] || return 0
    command -v tcsh >/dev/null 2>&1 || return 0
    local line key val
    while IFS= read -r line; do
        key="${line%%=*}"; val="${line#*=}"
        case "$key" in
            LM_LICENSE_FILE|SNPSLMD_LICENSE_FILE|CDS_LIC_FILE)
                # merge, keep order, drop duplicates and empty fields
                local cur="${!key:-}"
                val="$(printf '%s:%s' "$val" "$cur" | tr ':' '\n' | awk 'NF && !seen[$0]++' | paste -sd: -)"
                export "$key=$val" ;;
        esac
    done < <(env -i HOME="$HOME" PATH=/usr/bin:/bin tcsh -f -c "source $f >& /dev/null; env" 2>/dev/null)
}

_park_resolve() {  # print the real path of DIR/cur (or DIR itself)
    local d="$1"
    if [ -e "$d/cur" ]; then (cd "$d/cur" 2>/dev/null && pwd -P); elif [ -d "$d" ]; then echo "$d"; fi
}

: "${VCS_HOME:=$(_park_resolve "$CAD_ROOT/synopsys/vcs")}"
: "${SYN_HOME:=$(_park_resolve "$CAD_ROOT/synopsys/synthesis")}"
: "${XCELIUM_HOME:=$(_park_resolve "$CAD_ROOT/cadence/XCELIUM")}"
: "${ICC_HOME:=$(_park_resolve "$CAD_ROOT/synopsys/icc")}"
: "${PT_HOME:=$(_park_resolve "$CAD_ROOT/synopsys/primetime")}"
: "${ICC2_HOME:=$(_park_resolve "$CAD_ROOT/synopsys/icc2")}"
: "${INNOVUS_HOME:=$(_park_resolve "$CAD_ROOT/cadence/INNOVUS")}"
: "${SAED32_ROOT:=$CAD_ROOT/synopsys/SAED32_EDK}"
export VCS_HOME SYN_HOME XCELIUM_HOME ICC_HOME PT_HOME ICC2_HOME INNOVUS_HOME SAED32_ROOT

_park_prune_licenses() {
    # Drop license servers that do not accept a TCP connection within 1 s.  One
    # dead entry in the list costs every tool start a connect timeout per
    # checkout (measured: simulator start 20 s -> 0.5 s).  Entries that are
    # files, or have no port, are kept.  PARK_KEEP_ALL_LICENSES=1 skips this.
    [ -z "${PARK_KEEP_ALL_LICENSES:-}" ] || return 0
    command -v timeout >/dev/null 2>&1 || return 0
    local dead var e keep
    dead="$(
        printf '%s:%s:%s' "${LM_LICENSE_FILE:-}" "${SNPSLMD_LICENSE_FILE:-}" "${CDS_LIC_FILE:-}" \
            | tr ':' '\n' | awk 'NF && !seen[$0]++' \
            | while IFS= read -r e; do
                  case "$e" in
                      ?*@?*) ( timeout 1 bash -c "exec 3<>/dev/tcp/${e#*@}/${e%%@*}" 2>/dev/null \
                               || printf '%s\n' "$e" ) & ;;
                  esac
              done
        wait
    )"
    [ -n "$dead" ] || return 0
    for var in LM_LICENSE_FILE SNPSLMD_LICENSE_FILE CDS_LIC_FILE; do
        keep="$(printf '%s' "${!var:-}" | tr ':' '\n' | grep -vxF -e "$dead" | paste -sd: -)"
        # if nothing answered, keep the original list and let the tool report it
        [ -n "$keep" ] && export "$var=$keep"
    done
}

_park_prune_licenses() {
    # Drop license servers that do not accept a TCP connection within 1 s.  One
    # dead entry in the list costs every tool start a connect timeout per
    # checkout (measured: simulator start 20 s -> 0.5 s).  Entries that are
    # files, or have no port, are kept.  PARK_KEEP_ALL_LICENSES=1 skips this.
    [ -z "${PARK_KEEP_ALL_LICENSES:-}" ] || return 0
    command -v timeout >/dev/null 2>&1 || return 0
    local dead var e keep
    dead="$(
        printf '%s:%s:%s' "${LM_LICENSE_FILE:-}" "${SNPSLMD_LICENSE_FILE:-}" "${CDS_LIC_FILE:-}" \
            | tr ':' '\n' | awk 'NF && !seen[$0]++' \
            | while IFS= read -r e; do
                  case "$e" in
                      ?*@?*) ( timeout 1 bash -c "exec 3<>/dev/tcp/${e#*@}/${e%%@*}" 2>/dev/null \
                               || printf '%s\n' "$e" ) & ;;
                  esac
              done
        wait
    )"
    [ -n "$dead" ] || return 0
    for var in LM_LICENSE_FILE SNPSLMD_LICENSE_FILE CDS_LIC_FILE; do
        keep="$(printf '%s' "${!var:-}" | tr ':' '\n' | grep -vxF -e "$dead" | paste -sd: -)"
        # if nothing answered, keep the original list and let the tool report it
        [ -n "$keep" ] && export "$var=$keep"
    done
}

if [ -z "${PARK_ENV_LICENSES_DONE:-}" ]; then
    _park_import_csh "$CAD_ROOT/synopsys/CIC/license.cshrc"
    _park_import_csh "$CAD_ROOT/cadence/CIC/license.cshrc"
    : "${SNPSLMD_LICENSE_FILE:=${LM_LICENSE_FILE:-}}"
    : "${CDS_LIC_FILE:=${LM_LICENSE_FILE:-}}"
    export LM_LICENSE_FILE SNPSLMD_LICENSE_FILE CDS_LIC_FILE
    _park_prune_licenses
    export PARK_ENV_LICENSES_DONE=1
fi

_park_path_prepend() { case ":$PATH:" in *":$1:"*) ;; *) [ -d "$1" ] && PATH="$1:$PATH" ;; esac; }
[ -n "$XCELIUM_HOME" ] && _park_path_prepend "$XCELIUM_HOME/tools/bin"
[ -n "$PT_HOME" ]      && _park_path_prepend "$PT_HOME/bin"
[ -n "$ICC_HOME" ]     && _park_path_prepend "$ICC_HOME/bin"
[ -n "$SYN_HOME" ]     && _park_path_prepend "$SYN_HOME/amd64/syn/bin"
[ -n "$VCS_HOME" ]     && _park_path_prepend "$VCS_HOME/bin"
export PATH
export VCS_CC="${VCS_CC:-gcc}"

# Project Python (created by `make setup`)
_park_here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PARK_ROOT="$_park_here"
[ -x "$_park_here/.venv/bin/python" ] && _park_path_prepend "$_park_here/.venv/bin"
export PYTHONPATH="$_park_here/model:$_park_here/sim:$_park_here${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
unset -f _park_import_csh _park_resolve _park_path_prepend _park_prune_licenses
unset _park_here
