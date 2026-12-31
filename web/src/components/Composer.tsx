import { ArrowUp, Square } from "lucide-react";
import { useEffect, useRef } from "react";

interface Props {
  value: string;
  onChange: (value: string) => void;
  onSend: () => void;
  onStop: () => void;
  running: boolean;
  maxLength: number;
  label: string;
  placeholder: string;
  autoFocus?: boolean;
}

export function Composer(props: Props) {
  const field = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const el = field.current!;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 180)}px`;
  }, [props.value]);
  const ready = props.value.trim().length > 0 && !props.running;

  return (
    <form
      className="composer"
      onSubmit={(e) => {
        e.preventDefault();
        if (ready) props.onSend();
      }}
    >
      <textarea
        ref={field}
        rows={1}
        aria-label={props.label}
        placeholder={props.placeholder}
        value={props.value}
        maxLength={props.maxLength}
        autoFocus={props.autoFocus}
        onChange={(e) => props.onChange(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            if (ready) props.onSend();
          }
        }}
      />
      {props.running ? (
        <button type="button" className="send" onClick={props.onStop} aria-label="Stop">
          <Square size={16} fill="currentColor" />
        </button>
      ) : (
        <button className="send" disabled={!ready} aria-label="Send">
          <ArrowUp size={20} />
        </button>
      )}
    </form>
  );
}
