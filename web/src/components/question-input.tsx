import { useLayoutEffect, useRef, type ComponentProps } from "react";
import { cn } from "cn";

interface QuestionInputProps extends Omit<ComponentProps<"textarea">, "onChange" | "value" | "onSubmit"> {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
}

/** Grows with its text. Enter sends, Shift+Enter adds a line. */
export function QuestionInput({ value, onChange, onSubmit, onKeyDown, className, ...props }: QuestionInputProps) {
  const ref = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => {
    const box = ref.current;
    if (!box) return;
    box.style.height = "auto";
    box.style.height = `${box.scrollHeight}px`;
  }, [value]);
  return (
    <textarea
      {...props}
      ref={ref}
      rows={1}
      value={value}
      onChange={(event) => onChange(event.target.value)}
      onKeyDown={(event) => {
        onKeyDown?.(event);
        // Enter also picks a word in Japanese, Chinese and Korean input. Safari
        // says so only with key code 229.
        const composing = event.nativeEvent.isComposing || event.keyCode === 229;
        if (event.key !== "Enter" || event.shiftKey || composing) return;
        event.preventDefault();
        onSubmit();
      }}
      className={cn(
        "placeholder:text-muted-foreground block max-h-48 w-full resize-none overflow-y-auto bg-transparent text-base outline-none",
        className,
      )}
    />
  );
}
