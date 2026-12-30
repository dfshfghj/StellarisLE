#!/usr/bin/env bash
# Minimal headless launcher for Stellaris. Works both in the packaged layout
# (start.sh next to game/) and when copied directly into a game directory.
#   ./start.sh                 # boot to main menu, then interactive prompt
#   ./start.sh /path/save.sav  # load any save and enter the game, then prompt
# At the prompt, plain lines are sent to the in-game console; slash commands
# (/help, /save, /load, /pause, /resume, /menu, /newgame, /status, /quit) are
# handled by the launcher through the Engine API.
set -e
D=$(cd "$(dirname "$0")" && pwd)
if [ -f "$D/game/run_inside.sh" ] && [ -x "$D/game/stellaris" ]; then
  GAME="$D/game"
elif [ -f "$D/run_inside.sh" ] && [ -x "$D/stellaris" ]; then
  GAME="$D"
else
  echo "stellaris headless files not found next to $0" >&2
  exit 1
fi
export HOME="$D/home"
USER_DIR="$HOME/.local/share/Paradox Interactive/Stellaris"
LAUNCH_SAVE_DIR="$USER_DIR/save games/le_launch"
export LE_ENGINE_SOCK="${LE_ENGINE_SOCK:-min_headless_engine}"
mkdir -p "$D/run" "$LAUNCH_SAVE_DIR" "$USER_DIR/logs"
START_WITH_SAVE=0
if [ $# -ge 1 ]; then
  if [ ! -f "$1" ]; then
    echo "save not found: $1" >&2
    exit 1
  fi
  START_WITH_SAVE=1
  cp -f "$1" "$LAUNCH_SAVE_DIR/save.sav"
  printf '{\n\t"title":\t"%s",\n\t"desc":\t"%s",\n\t"date":\t""\n}\n' \
    "save games/le_launch/save" "headless save" > "$USER_DIR/continue_game.json"
else
  rm -f "$USER_DIR/continue_game.json"
fi

# Thin Engine API client over AF_UNIX. The minimal rootfs has perl (with the
# core Socket module), so no extra compiled helper binary is required.
le_engine() {
  LC_ALL=C LANG=C perl - "$LE_ENGINE_SOCK" "$@" <<'PERL'
use strict;
use warnings;
use Socket qw(AF_UNIX SOCK_STREAM);
my $sock_name = shift @ARGV;
my $cmd = shift @ARGV;
sub jstr {
  my ($s) = @_;
  $s =~ s/\\/\\\\/g;
  $s =~ s/"/\\"/g;
  $s =~ s/\n/\\n/g;
  $s =~ s/\r/\\r/g;
  $s =~ s/\t/\\t/g;
  return '"' . $s . '"';
}
sub connect_eng {
  my ($name) = @_;
  socket(my $s, AF_UNIX, SOCK_STREAM, 0) or die "socket: $!\n";
  my $addr = pack("S", AF_UNIX) . "\0" . $name;
  connect($s, $addr) or die "connect $name: $!\n";
  return $s;
}
sub call_op {
  my ($op, $payload, $s) = @_;
  $s ||= connect_eng($sock_name);
  my $hdr = pack("VvvvvVV", 0x5041454c, 2, $op, 0, 0, 1, length($payload));
  my $out = $hdr . $payload;
  my $off = 0;
  while ($off < length($out)) {
    my $w = syswrite($s, $out, length($out) - $off, $off);
    die "write failed: $!\n" unless defined $w && $w > 0;
    $off += $w;
  }
  my $rh = '';
  while (length($rh) < 20) {
    my $buf; my $n = sysread($s, $buf, 20 - length($rh));
    die "closed before response\n" unless defined $n && $n > 0;
    $rh .= $buf;
  }
  my ($magic, $ver, $rop, $status, $flags, $rid, $plen) = unpack("VvvvvVV", $rh);
  die "bad frame\n" unless $magic == 0x5041454c;
  my $resp = '';
  while (length($resp) < $plen) {
    my $buf; my $n = sysread($s, $buf, $plen - length($resp));
    die "closed in payload\n" unless defined $n && $n > 0;
    $resp .= $buf;
  }
  return ($status, $resp);
}
my $status = 0;
my $resp = '';
if ($cmd eq 'wait') {
  my $timeout = shift @ARGV || 180;
  my $want_ingame = (shift @ARGV || '') eq 'ingame';
  my $deadline = time() + $timeout;
  my $ok = 0;
  while (time() < $deadline) {
    my $s = eval { connect_eng($sock_name) };
    if ($s) {
      my ($st, $r);
      my $ok_call = eval {
        if ($want_ingame) {
          ($st, $r) = call_op(2, '', $s);
        } else {
          ($st, $r) = call_op(1, 'ping', $s);
        }
        1;
      };
      if ($ok_call && $st == 0) {
        if (!$want_ingame && $r eq 'ping') { close($s); $ok = 1; last; }
        if ($want_ingame && length($r) >= 43 && ord(substr($r, 42, 1)) != 0) {
          close($s); $ok = 1; last;
        }
      }
      close($s);
    }
    select(undef, undef, undef, 0.1);
  }
  if ($ok) { print($want_ingame ? "engine ready (ingame)\n" : "engine ready\n"); exit 0; }
  print STDERR "engine socket not ready (timeout)\n";
  exit 1;
}
if ($cmd eq 'status') {
  ($status, $resp) = call_op(2, '');
  if ($status == 0 && length($resp) >= 48) {
    my ($api, $proto, $schema, $gid, $caps, $gday, $year, $month, $day,
        $raw, $speed, $paused, $popup, $ingame, $pad, $pid) =
      unpack("VVVQ<VVvCCVVCCCCV", substr($resp, 0, 48));
    printf "screen=%s day_index=%u date=%04u.%02u.%02u speed=%u paused=%s popup=%s country=%u api=%u\n",
      ($ingame ? "ingame" : "frontend"), $gday, $year, $month, $day,
      $speed, ($paused ? "true" : "false"), ($popup ? "true" : "false"), $pid, $api;
    exit 0;
  }
  print STDERR "status failed: engine_status=$status\n";
  exit 1;
}
my ($op, $payload) = (0, '');
if ($cmd eq 'console') {
  my $line = shift @ARGV;
  $line = '' unless defined $line;
  if ($line eq '') { print STDERR "usage: console <line>\n"; exit 2; }
  $op = 28; $payload = '{"line":' . jstr($line) . '}';
} elsif ($cmd eq 'save') {
  my $name = shift @ARGV;
  $name = '' unless defined $name;
  $name =~ s/^\s+|\s+$//g;
  if ($name eq '') { print STDERR "usage: save <name>\n"; exit 2; }
  $op = 24; $payload = '{"name":' . jstr($name) . '}';
} elsif ($cmd eq 'load') {
  my $path = shift @ARGV;
  my $wait = shift @ARGV || 120000;
  if (!defined $path || $path eq '') { print STDERR "usage: load <path>\n"; exit 2; }
  $op = 25; $payload = '{"path":' . jstr($path) . ',"wait_ms":' . int($wait) . '}';
} elsif ($cmd eq 'pause') {
  my $paused = shift @ARGV;
  my $speed = shift @ARGV;
  $paused = 1 unless defined $paused;
  my $p = ($paused eq '0' || $paused eq 'false') ? 'false' : 'true';
  $payload = '{"paused":' . $p;
  $payload .= ',"speed":' . int($speed) if defined $speed && $speed =~ /^\d+$/;
  $payload .= '}';
  $op = 29;
} elsif ($cmd eq 'speed') {
  my $speed = shift @ARGV;
  if (!defined $speed || $speed !~ /^[1-5]$/) {
    print STDERR "usage: speed <1..5>\n"; exit 2;
  }
  $op = 29; $payload = '{"speed":' . int($speed) . '}';
} elsif ($cmd eq 'menu') {
  my $wait = shift @ARGV || 120000;
  $op = 30; $payload = '{"wait_ms":' . int($wait) . '}';
} elsif ($cmd eq 'newgame') {
  my $design = shift @ARGV;
  my $wait = shift @ARGV || 180000;
  $design = '0' unless defined $design && $design ne '';
  my $djson = ($design =~ /^0x[0-9a-fA-F]+$/) ? $design : int($design);
  $op = 31; $payload = '{"design":' . $djson . ',"wait_ms":' . int($wait) . '}';
} elsif ($cmd eq 'quit') {
  $op = 32; $payload = '{}';
} else {
  print STDERR "unknown engine command: $cmd\n"; exit 2;
}
eval {
  ($status, $resp) = call_op($op, $payload);
};
if ($@) {
  print STDERR $@;
  exit 1;
}
if ($status != 0 && $resp eq '') {
  print STDERR "engine_status=$status\n";
  exit 1;
}
print $resp, "\n";
exit 0;
PERL
}

# Keep the game's stdin on /dev/null so the terminal belongs to this shell.
bash "$GAME/run_inside.sh" < /dev/null &
RUN_PID=$!
cleanup() {
  if kill -0 "$RUN_PID" 2>/dev/null; then
    le_engine quit >/dev/null 2>&1 || true
  fi
}
trap cleanup INT TERM

echo "Stellaris headless starting (pid $RUN_PID)..."
if [ "$START_WITH_SAVE" = 1 ]; then
  le_engine wait 300 ingame || echo "warning: game did not enter ingame yet; /status will show current state."
else
  le_engine wait 180 || echo "warning: engine API socket not ready yet; /status will work once loading finishes."
fi

show_help() {
  cat <<'EOF'
Commands:
  <text>             send a console command to the in-game CConsole
  /console <text>    same, but allows a leading slash
  /save [name]       save the current game (default: quicksave)
  /load <name|path>  load a save name under save games, or a readable file path
  /pause             pause the game
  /resume            resume the game
  /speed <1..5>      set game speed without changing pause state
  /menu              resign and return to the main menu
  /newgame [design]  start a new random game, or a design pointer (0x...)
  /status            show screen, date index, speed and paused state
  /quit              cleanly quit the game and launcher
  /help              show this help
EOF
}

load_save_arg() {
  local arg="$1" src=""
  if [ -z "$arg" ]; then
    return 1
  fi
  if [ -f "$arg" ]; then
    src="$arg"
  elif [ -f "$USER_DIR/$arg" ]; then
    src="$USER_DIR/$arg"
  elif [ -f "$LAUNCH_SAVE_DIR/$arg" ]; then
    src="$LAUNCH_SAVE_DIR/$arg"
  elif [ -f "$LAUNCH_SAVE_DIR/$arg.sav" ]; then
    src="$LAUNCH_SAVE_DIR/$arg.sav"
  else
    local f
    for f in "$USER_DIR/save games"/*/"$arg" "$USER_DIR/save games"/*/"$arg.sav"; do
      if [ -f "$f" ]; then src="$f"; break; fi
    done
  fi
  [ -n "$src" ] || return 1
  cp -f "$src" "$LAUNCH_SAVE_DIR/load.sav" || return 1
  printf '%s\n' "save games/le_launch/load.sav"
}

set +e
while kill -0 "$RUN_PID" 2>/dev/null; do
  printf 'stellaris> '
  if ! IFS= read -r line; then
    echo
    break
  fi
  line="${line%$'\r'}"
  [ -z "$line" ] && continue
  case "$line" in
    /\?|/help)
      show_help
      ;;
    '/status'|/status\ *)
      le_engine status || true
      ;;
    /pause|/pause\ *)
      le_engine pause 1 || true
      ;;
    /resume|/resume\ *|/continue|/continue\ *)
      le_engine pause 0 || true
      ;;
    /speed|/speed\ *)
      speed="${line#/speed}"
      speed="${speed# }"
      le_engine speed "$speed" || true
      ;;
    /save|/save\ *)
      name="${line#/save}"
      name="${name# }"
      [ -z "$name" ] && name="quicksave"
      le_engine save "$name" || true
      ;;
    /load|/load\ *)
      arg="${line#/load}"
      arg="${arg# }"
      target=$(load_save_arg "$arg")
      if [ -z "$target" ]; then
        echo "save not found: $arg"
      else
        le_engine load "$target" 120000 || true
      fi
      ;;
    /menu|/menu\ *)
      le_engine menu 120000 || true
      ;;
    /newgame|/newgame\ *)
      design="${line#/newgame}"
      design="${design# }"
      [ -z "$design" ] && design="0"
      le_engine newgame "$design" 180000 || true
      ;;
    /quit|/exit|/quit\ *|/exit\ *)
      le_engine quit || true
      break
      ;;
    /console\ *)
      text="${line#/console}"
      text="${text# }"
      le_engine console "$text" || true
      ;;
    /*)
      echo "unknown command: ${line%% *} (try /help)"
      ;;
    *)
      le_engine console "$line" || true
      ;;
  esac
done
if kill -0 "$RUN_PID" 2>/dev/null; then
  le_engine quit >/dev/null 2>&1 || true
fi
wait "$RUN_PID" 2>/dev/null
RC=$?
if [ -f "$GAME/game.rc" ]; then
  RC=$(cat "$GAME/game.rc" 2>/dev/null || echo "$RC")
fi
echo "Stellaris exited (rc=$RC)."
exit "${RC:-0}"