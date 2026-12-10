import { useState } from "react";
import { ChevronDown } from "lucide-react";
import { api, ApiError, type SettingsSummary } from "@/api";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

/** The chat model, from the provider chosen in Settings. */
export function ModelPicker({ settings, onChange }: { settings: SettingsSummary; onChange: () => void }) {
  const { chat_provider, chat_model, embedding } = settings;
  const [models, setModels] = useState<string[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const attempt = async (work: () => Promise<void>) => {
    setError(null);
    try {
      await work();
    } catch (error) {
      setError(error instanceof ApiError ? error.message : String(error));
    }
  };
  // Asked for each time: a local server's models change as they are installed.
  const load = () => attempt(async () => setModels(await api.models(chat_provider)));
  const choose = (model: string) =>
    attempt(async () => {
      await api.saveSettings({ chat_provider, chat_model: model, embedding });
      onChange();
    });

  return (
    <div className="flex min-w-0 items-center gap-2">
      <DropdownMenu onOpenChange={(open) => open && void load()}>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="sm" className="text-muted-foreground min-w-0 shrink" aria-label={`Model: ${chat_model || "none"}`}>
            <span className="truncate">{chat_model || "Choose a model"}</span>
            <ChevronDown aria-hidden />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" side="top" className="max-h-72 max-w-[min(90vw,28rem)]">
          {!models && <DropdownMenuItem disabled>{error ?? "Loading models…"}</DropdownMenuItem>}
          {models?.length === 0 && <DropdownMenuItem disabled>No models found. Check Settings.</DropdownMenuItem>}
          <DropdownMenuRadioGroup value={chat_model} onValueChange={(model) => void choose(model)}>
            {models?.map((model) => (
              <DropdownMenuRadioItem key={model} value={model} className="break-all">
                {model}
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
        </DropdownMenuContent>
      </DropdownMenu>
      {error && models && (
        <span role="alert" className="text-destructive truncate text-[13px]" title={error}>
          {error}
        </span>
      )}
    </div>
  );
}
