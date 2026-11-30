#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

if [[ -z ${FFMPEG:-} ]]; then
    if command -v ffmpeg >/dev/null; then
        FFMPEG=ffmpeg
    else
        FFMPEG=$("${PYTHON:-python}" -c 'from imageio_ffmpeg import get_ffmpeg_exe; print(get_ffmpeg_exe())')
    fi
fi

input=${1:-data/reference.mkv}
high=${TOP_KBPS:-2000}
if [[ ! $high =~ ^[1-9][0-9]{1,5}$ ]]; then
    printf 'Set TOP_KBPS to an integer between 10 and 999999 kbit/s.\n' >&2
    exit 1
fi
mid=$(( (high * 854 * 480 + 460800) / 921600 ))
low=$(( (high * 640 * 360 + 460800) / 921600 ))
mkdir -p stream/hls/{720p,480p,360p}

graph='[0:v]fps=15,split=3[a][b][c];[a]scale=1280:720,setsar=1[v0];[b]scale=854:480,setsar=1[v1];[c]scale=640:360,setsar=1[v2]'
arguments=(
    -hide_banner -loglevel error -nostdin -y -i "$input"
    -filter_complex_threads 3 -filter_complex "$graph"
    -map '[v0]' -map '[v1]' -map '[v2]' -an
    -c:v libx264 -preset veryfast -pix_fmt yuv420p -threads:v 3
    -g 30 -keyint_min 30 -sc_threshold 0 -flags +cgop
    -b:v:0 "${high}k" -maxrate:v:0 "$(( high * 11 / 10 ))k" -bufsize:v:0 "$(( high * 2 ))k"
    -b:v:1 "${mid}k" -maxrate:v:1 "$(( mid * 11 / 10 ))k" -bufsize:v:1 "$(( mid * 2 ))k"
    -b:v:2 "${low}k" -maxrate:v:2 "$(( low * 11 / 10 ))k" -bufsize:v:2 "$(( low * 2 ))k"
    -f hls -hls_time 2 -hls_playlist_type vod -hls_flags independent_segments
    -master_pl_name master.m3u8 -var_stream_map 'v:0,name:720p v:1,name:480p v:2,name:360p'
    -hls_segment_filename 'stream/hls/%v/seg-%03d.ts' 'stream/hls/%v/index.m3u8'
)
"$FFMPEG" "${arguments[@]}"
master=$(<stream/hls/master.m3u8)
printf '%s\n' "$master" > stream/hls/master.m3u8
printf 'HLS: %s / %s / %s kbit/s\n' "$high" "$mid" "$low"
