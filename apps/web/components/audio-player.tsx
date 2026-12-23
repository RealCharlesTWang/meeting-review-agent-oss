"use client";

import { Pause, Play, RotateCw, Volume2, VolumeX } from "lucide-react";
import {
  forwardRef,
  useCallback,
  useImperativeHandle,
  useRef,
  useState,
  type CSSProperties,
} from "react";
import { formatTime } from "../lib/display";
import { useLocale } from "./locale-provider";

const COPY = {
  en: {
    pause: "Pause recording",
    play: "Play recording",
    loadError: "Could not load audio",
    reload: "Reload",
    position: "Playback position",
    unmute: "Unmute",
    mute: "Mute",
  },
  zh: {
    pause: "暂停录音",
    play: "播放录音",
    loadError: "录音加载失败",
    reload: "重新加载",
    position: "录音进度",
    unmute: "取消静音",
    mute: "静音",
  },
};

export interface AudioControls {
  seek: (seconds: number) => void;
}

export const AudioPlayer = forwardRef<AudioControls, { source: string }>(function AudioPlayer(
  { source },
  ref,
) {
  const { locale } = useLocale();
  const copy = COPY[locale];
  const element = useRef<HTMLAudioElement>(null);
  const pendingSeek = useRef<number | null>(null);
  const [duration, setDuration] = useState(0);
  const [currentTime, setCurrentTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [muted, setMuted] = useState(false);
  const [loadError, setLoadError] = useState(false);

  const seek = useCallback((seconds: number) => {
    const audio = element.current;
    if (!audio) return;
    const time = Math.max(0, seconds);
    if (audio.readyState === HTMLMediaElement.HAVE_NOTHING) {
      pendingSeek.current = time;
      setCurrentTime(time);
      return;
    }
    const position = Number.isFinite(audio.duration) ? Math.min(time, audio.duration) : time;
    audio.currentTime = position;
    setCurrentTime(position);
  }, []);

  useImperativeHandle(ref, () => ({ seek }), [seek]);

  function onMetadata() {
    const audio = element.current;
    if (!audio) return;
    setDuration(Number.isFinite(audio.duration) ? audio.duration : 0);
    if (pendingSeek.current !== null) {
      const time = pendingSeek.current;
      pendingSeek.current = null;
      seek(time);
    }
  }

  async function togglePlay() {
    const audio = element.current;
    if (!audio) return;
    if (!audio.paused) {
      audio.pause();
      return;
    }
    try {
      await audio.play();
    } catch (error) {
      if (!(error instanceof DOMException && error.name === "AbortError")) setLoadError(true);
    }
  }

  function reload() {
    const audio = element.current;
    if (!audio) return;
    pendingSeek.current = currentTime;
    setLoadError(false);
    audio.load();
  }

  const percent = duration ? (Math.min(currentTime, duration) / duration) * 100 : 0;

  return (
    <div className="audio-player">
      <audio
        ref={element}
        src={source}
        preload="metadata"
        onLoadedMetadata={onMetadata}
        onDurationChange={onMetadata}
        onTimeUpdate={(event) => setCurrentTime(event.currentTarget.currentTime)}
        onPlaying={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onEnded={() => setPlaying(false)}
        onError={() => setLoadError(true)}
      />
      <button
        type="button"
        className="audio-play"
        aria-label={playing ? copy.pause : copy.play}
        onClick={togglePlay}
        disabled={loadError}
      >
        {playing ? <Pause size={17} fill="currentColor" /> : <Play size={17} fill="currentColor" />}
      </button>
      <div className="audio-timeline">
        {loadError ? (
          <div className="audio-error" role="status">
            <span>{copy.loadError}</span>
            <button type="button" className="text-button" onClick={reload}>
              <RotateCw size={13} aria-hidden="true" /> {copy.reload}
            </button>
          </div>
        ) : (
          <input
            className="audio-range"
            type="range"
            aria-label={copy.position}
            aria-valuetext={formatTime(currentTime)}
            min={0}
            max={duration || 1}
            step="any"
            value={duration ? Math.min(currentTime, duration) : 0}
            disabled={!duration}
            style={{ "--seek-progress": `${percent}%` } as CSSProperties}
            onChange={(event) => seek(Number(event.currentTarget.value))}
          />
        )}
      </div>
      <div className="audio-time">
        <strong>{formatTime(currentTime)}</strong>
        <span>/ {duration ? formatTime(duration) : "--:--"}</span>
      </div>
      <button
        type="button"
        className="icon-button audio-mute"
        aria-label={muted ? copy.unmute : copy.mute}
        onClick={() => {
          if (element.current) {
            element.current.muted = !element.current.muted;
            setMuted(element.current.muted);
          }
        }}
      >
        {muted ? <VolumeX size={17} /> : <Volume2 size={17} />}
      </button>
    </div>
  );
});
