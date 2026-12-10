import { useState } from "react";
import { ArrowUp, Square } from "lucide-react";
import type { SettingsSummary } from "@/api";
import { ModelPicker } from "@/components/model-picker";
import { QuestionInput } from "@/components/question-input";
import { Button } from "@/components/ui/button";

// What was typed but not sent, while another conversation or screen is open.
const drafts = new Map<string | null, string>();

interface ComposerProps {
  conversation: string | null;
  folder: string;
  settings: SettingsSummary;
  answering: boolean;
  onAsk: (question: string) => void;
  onStop: () => void;
  onSettingsChange: () => void;
}

export function Composer({ conversation, folder, settings, answering, onAsk, onStop, onSettingsChange }: ComposerProps) {
  const [text, setText] = useState(drafts.get(conversation) ?? "");
  function change(value: string) {
    drafts.set(conversation, value);
    setText(value);
  }
  function submit() {
    if (answering || !text.trim()) return;
    change("");
    onAsk(text.trim());
  }
  return (
    <div className="border-t px-4 py-3 sm:px-8">
      <div className="focus-within:border-ring bg-card mx-auto max-w-[680px] rounded-lg border px-3 pt-3 pb-2">
        <QuestionInput
          aria-label="Question"
          placeholder={`Ask about the files in ${folder}…`}
          autoFocus
          value={text}
          onChange={change}
          onSubmit={submit}
        />
        <div className="mt-1.5 -ml-2 flex items-center justify-between gap-2">
          <ModelPicker key={settings.chat_provider} settings={settings} onChange={onSettingsChange} />
          {answering ? (
            <Button variant="outline" size="sm" onClick={onStop}>
              <Square className="fill-current" aria-hidden /> Stop
            </Button>
          ) : (
            <Button size="sm" disabled={!text.trim()} onClick={submit}>
              <ArrowUp aria-hidden /> Ask
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}
