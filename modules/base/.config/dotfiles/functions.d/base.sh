#!/bin/sh


###################### Most useful things ######################


# Go up N directories (default 1): `up 3` is `cd ../../..`
up() {
  local path="" i
  for ((i = 0; i < ${1:-1}; i++)); do
    path+="../"
  done
  cd "$path"
}


# Open files, URLs or directories (default `.`) with xdg-open, fully detached:
# no blocking, no job notices, no output in the terminal (it is discarded)
open() {
  if ! command -v xdg-open >/dev/null 2>&1; then
    echo "open: xdg-open not found" >&2
    return 1
  fi
  [ "$#" -eq 0 ] && set -- .
  local target
  for target in "$@"; do
    setsid -f xdg-open "$target" </dev/null >/dev/null 2>&1
  done
}


# Fuzzy-pick a bashmark (from ~/.sdirs) and open nvim there
proj() {
  if [ "$#" -ge 2 ]; then
    echo "proj: too many arguments" >&2
    return 1
  fi

  local entries
  entries=$(grep '^export DIR_' ~/.sdirs \
    | sed 's/export DIR_\([^=]*\)="\(.*\)"/\1\t\2/')

  if [ "$#" -eq 1 ]; then
    local exact
    exact=$(echo "$entries" | awk -F'\t' -v name="$1" '$1 == name {print $2}')
    if [ -n "$exact" ]; then
      cd "$(eval echo "$exact")" && nvim
      return
    fi
  fi

  local dir
  dir=$(echo "$entries" \
    | fzf --with-nth=1 ${1:+--query="$1"} \
    | cut -f2)
  [ -n "$dir" ] && cd "$(eval echo "$dir")" && nvim
}

_proj_complete() {
  local cur="${COMP_WORDS[COMP_CWORD]}"
  local bookmarks
  bookmarks=$(grep '^export DIR_' ~/.sdirs | sed 's/export DIR_\([^=]*\)=.*/\1/')
  COMPREPLY=($(compgen -W "$bookmarks" -- "$cur"))
}
complete -F _proj_complete proj


# Save the current working directory into a variable as a name so you can later cd $var_name to get back to it
# you can achieve this same behavior with the bashmarks extension though those paths last for more than one session
sd() {
    eval "$1='$(pwd)'"
}


DID_I_FUCKING_STUTTER() {
    local last_command
    last_command=$(fc -ln -1)
    sudo bash -c "$last_command"
}


myMount() {
    sudo mount "$1" /mnt/usb/
    cd /mnt/usb/
}

myUmount() {
    sudo umount /mnt/usb/
    sync
}

myCryptMount() {
    sudo cryptsetup open "$1" myusb
    sudo mount /dev/mapper/myusb /mnt/usb/
    cd /mnt/usb/
}

myCryptUmount() {
    sudo umount /mnt/usb/
    sudo cryptsetup close myusb
    sync
}


# Shutdown function (with help from ChatGPT)
# Shuts down the pc and you can specify the amount of seconds it waits before it shuts down with argument 1
# If no argument is given it will default to some amount of seconds (currently 6)
# You can press Ctrl C to cancel or close the terminal in which this script is executed (unless the process persists like in tmux)
myShutdown() {
    secs=${1:-30}
    while [ $secs -gt 0 ]; do
        echo -ne "$secs Seconds till shut down (type 'now' to skip waiting)\033[0K\r"
	sleep 1
        if read -t 1 -n 3 input; then
            # Check if the input is 'now'
            if [[ $input == "now" ]]; then
                echo -ne "\nShutting down now!\n"
                systemctl poweroff
            fi
        fi
	: $((secs--))
    done
    systemctl poweroff
}

myReboot() {
    secs=${1:-30}
    while [ $secs -gt 0 ]; do
        echo -ne "$secs Seconds till reboot (type 'now' to skip waiting)\033[0K\r"
	sleep 1
        if read -t 1 -n 3 input; then
            # Check if the input is 'now'
            if [[ $input == "now" ]]; then
                echo -ne "\nRebooting now!\n"
                systemctl reboot
            fi
        fi
	: $((secs--))
    done
    systemctl reboot
}

myHibernate() {
    # sudo echo ""
    mem_str="$(free -h | sed -n '2 p' | awk '{print $7}')"
    mem=${mem_str%Gi} # split the Gi from the number of free gigs
    # TODO right now disabling this check by just setting mem manually to 16
    mem=16

    if [ "$(echo "$mem >= 8" | bc -l)" -eq 1 ]; then
        # echo 0 | sudo tee /sys/power/image_size
        systemctl hibernate
    else
        echo "Warning: less than 8 Gigs of RAM available, hibernation could fail" && free -h && return 1
    fi
}






# TODO: move this to a better spot
prettyDf() { # Call df for viewing remaining and total space on harddisk but present it in an easily viewable way
    echo "Remaining Space on disk (might not be 100% accurate)"
    echo ""
    df -h --total | head -n 1
    df -h --total | tail -n 1
}


cw () {
    cd $1
    ls
}

myHibernateDropCachesIfTooLittleRAM() {
    sudo echo ""
    if ! myHibernate; then
        myDropCaches
        sleep 1
        myHibernate
    fi
}


# Testing this function
myDropCaches() {
    sudo sh -c 'echo 3 > /proc/sys/vm/drop_caches'
}


myVeracryptMount() {
    if [ "$#" -ne 2 ]; then
        echo "$0 - 2 arguments required, container and mount point"
        return 1
    fi
    sudo veracrypt --text --pim=0 --keyfiles="" --protect-hidden=no --mount "$1" "$2" && cd "$2"
}

myVeracryptDismount() {
    sudo veracrypt --dismount
}
alias myVeracryptUmount=myVeracryptDismount

myVeracryptCreate() {
    if [ "$#" -ne 1 ]; then
        echo "$0 - 1 argument required, container name"
        return 1
    fi
    sudo veracrypt --text --create "$1"
}


mkcdir () {
    if [ "$#" -ne 1 ]; then
        echo "mkcdir - Error: 1 argument required, directory name"
        return 1
    fi
    mkdir -p -- "$1" &&
    builtin cd -P -- "$1"
}

# Quick throwaway Claude session (haiku) in a fresh timestamped dir under
# ~/Main/Everything/temp, told to answer briefly and to change nothing unless
# asked. Arguments go to claude, e.g. `qc "one-off question"`. After claude
# exits it asks whether to keep the session (default yes):
#   yes: the shell stays in the dir, and qc_summary.py adds an empty
#        "<dir>_<phrase>.md" sidecar next to it, in the background (errors:
#        ~/.cache/qc_summary.log)
#   n:   qc_discard.py deletes the dir and claude's saved session
# Closing the terminal instead of exiting claude keeps it, without a sidecar.
_QC_PROMPT='This is a quick-question session. Answer immediately and briefly.
- Asked for a command or syntax (also tersely, e.g. "bash format /dev/sdX to FAT"): reply with the command in a code block and run nothing, not even checks. If it destroys data, put one short warning line starting with ⚠️ before it.
- Asked a question that needs current or local facts (latest releases, free disk space): look it up yourself with web search or read-only commands, without asking first.
- Change something (write, delete, install, configure, format, send) only when the user explicitly tells you to do it.'

qc() {
    local dir base n=1 status reply=
    base="$HOME/Main/Everything/temp/$(date +%Y-%m-%d-%H%M%S)"
    dir=$base
    mkdir -p -- "${base%/*}" "$HOME/.cache" || return
    # never reuse a dir: answering "n" below deletes it
    until mkdir -- "$dir" 2>/dev/null; do
        [ -e "$dir" ] || { mkdir -- "$dir"; return 1; }
        n=$((n + 1))
        dir=$base-$n
    done
    builtin cd -- "$dir" || return
    claude --model haiku --allowedTools WebSearch \
        --append-system-prompt "$_QC_PROMPT" "$@"
    status=$?
    if [ -t 0 ]; then
        printf 'Keep this session? [Y/n] '
        read -r reply || reply=
    fi
    case $reply in
        [nN]|[nN][oO])
            if python3 "$HOME/.config/dotfiles/qc_discard.py" "$dir"; then
                builtin cd -- "${dir%/*}"
                return "$status"
            fi
            echo "Session kept." ;;
    esac
    setsid -f python3 "$HOME/.config/dotfiles/qc_summary.py" "$dir" \
        </dev/null >/dev/null 2>>"$HOME/.cache/qc_summary.log"
    return "$status"
}

prefix() {
    mv -i "$1" "$2$1"
}

# Show current dir's contents sorted by size (human readable).
# If an entry has a sidecar note file named "<entry>_<something>.md",
# show that note's name (minus .md) instead of the raw entry name.
duh() {
    du -h --max-depth=1 |
    sort -hr |
    while IFS=$'\t' read -r size path; do
        prefix=${path#./}

        if [ "$prefix" = "." ]; then
            printf '%s\t%s\n' "$size" "$path"
            continue
        fi

        sidecar=$(find . -maxdepth 1 -type f -name "${prefix}_*.md" -print -quit)

        if [ -n "$sidecar" ]; then
            name=${sidecar#./}
            name=${name%.md}
            printf '%s\t%s\n' "$size" "$name"
        else
            printf '%s\t%s\n' "$size" "$prefix"
        fi
    done
}

########################################################



# `everything` itself is a function so that `everything new` and `everything
# remove` can change the shell's dir: `new` creates the next entry and prints its
# path (see below), `remove` deletes the entry you're in and prints the parent
# dir. A subprocess can't cd for the shell, so this does it with that output.
# Everything else is passed straight through to the command
# (~/.local/bin/everything).
#
# `everything new` quick-creates the next numbered location in an "Everything"
# dir (~/Main/Everything/-style: entries named "<yy><seq>[-<suffix>]" plus a
# matching empty sidecar file "<entry>_<snake_case_description>[_@tag...].md",
# see duh() above). Run it from inside an Everything dir; an empty dir starts a
# new one (asking first if its name has no "everything" in it; --yes skips that).
# The suffix is the one in the dir's hidden ".mynew-suffix", else ~/.devbox_id,
# else asked once; the one used is saved there. --suffix S: this entry only;
# --ask-suffix: ask and replace.
#
# Usage: everything new "description" [tag ...] [--suffix S | --ask-suffix] [--yes]
#   tags may be passed with or without a leading "@" (e.g. "ai" or "@ai"), or
#   inside the description: everything new "some idea_@ai_@ops"
everything() {
    if [ "$1" != remove ] && [ "$1" != new ]; then
        command everything "$@"
        return
    fi
    local dir
    dir=$(command everything "$@") || return
    if [ -d "$dir" ]; then
        cd -- "$dir"
    else
        printf '%s\n' "$dir"  # e.g. --help output
    fi
}


# Shared tail for ge/gel: the matching (id or sidecar text, fzf on several
# matches) is done by `everything goto` (see ~/.local/bin/everything); this
# only does the cd, which a subprocess can't do for the shell.
# $1 = label for messages ("ge"/"gel"), rest = passed to `everything goto`.
_ge_cd() {
    local label="$1" dir
    shift
    dir=$(everything goto --label "$label" "$@") || return
    if [ -d "$dir" ]; then
        cd -- "$dir"
    else
        printf '%s\n' "$dir"  # e.g. --help output
    fi
}

# g (bashmarks) + e (Everything): jump to an entry in the dir of the bashmark
# "e" (see bashmarks.sh), by numeric id (optionally with year) or by free text
# searched against sidecar names. One match: cd straight in; several: fzf.
# With -a/--all, search every Everything dir (the ones `everything list` shows) instead.
#
# Usage: ge [-a|--all] <id> [year]
#        ge [-a|--all] <text>
#        ge                -> the "e" dir itself
#   ge 1        -> ~/Main/Everything/<any year>0001[-suffix] (several years: fzf)
#   ge 1 25     -> .../250001[-suffix]
#   ge 1 2025   -> .../250001[-suffix]
#   ge 250001   -> .../250001[-suffix]
#   ge fire     -> greps sidecars for "fire"
#   ge -a fire  -> greps sidecars in every Everything dir
ge() {
    _ge_cd ge "$@"
}

# Same as ge, but searches the current directory instead of the "e" bashmark -
# handy when you're already inside an Everything dir. No --all.
#
# Usage: gel <id> [year]
#        gel <text>
gel() {
    if [ -z "$1" ]; then
        echo "usage: gel <id-or-text> [year]" >&2
        return 1
    fi
    _ge_cd gel --dir "$PWD" "$@"
}

# c(d) e(verything): jump to one of the Everything dirs `everything list` shows. The
# picking is done by `everything pick` (see ~/.local/bin/everything); this only
# does the cd, which a subprocess can't do for the shell.
#
# Usage: cde [<text>]
#   cde          -> fzf picker over every Everything dir
#   cde archive  -> cd straight in if one path contains "archive", else picker
cde() {
    local dir
    dir=$(everything pick "$@") || return
    if [ -d "$dir" ]; then
        cd -- "$dir" && echo "cde: ${dir/#"$HOME"/\~}"
    else
        printf '%s\n' "$dir"  # e.g. --help output
    fi
}

# To list the entries of the Everything dir you're in, use `e ls`
# (`everything ls`); see ~/.local/bin/everything.


################## Cut copy and paste functions ########

# used for quickly cutting, copying and pasting files
# use cut or copy command to mark a file then go to
# a different dir and use the paste command to move or
# copy the input there
# Currently (07.07.2024) using the commands
# myCut   / mycut   / c
# myCopy  / mycopy  / y
# myPaste / mypaste / p
# source ~/Main/Scripts/CutCopyPaste/cutcopypaste_aliases.sh

########################################################


##### Mark directory and then move there functions #####

# TODO implement this again. I did have this but then I
#      deleted the script by accident
# Sort of the reverse of my custom cut copy and paste
# commands
# because with the cut copy and paste commands you first
# select a file to be cut or copied and then call the
# paste function in the target directory
#
# with the functions defined in here you mark a directory
# as the target directory then you can call functions to
# move or copy files and directories to that place
# source ~/.myTargetDirThenMoveFilesThere.sh

########################################################




