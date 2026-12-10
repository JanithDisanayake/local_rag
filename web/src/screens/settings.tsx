import { setTheme, useTheme, type Theme } from "@/lib/theme";

const THEMES: { value: Theme; label: string }[] = [
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
  { value: "system", label: "System" },
];

export function SettingsScreen() {
  const theme = useTheme();
  return (
    <div className="mx-auto flex max-w-[680px] flex-col gap-6 px-4 py-8 sm:px-8">
      <h1 className="text-xl font-semibold">Settings</h1>
      <fieldset>
        <legend className="text-muted-foreground mb-1.5 text-[13px]">Appearance</legend>
        <div className="flex w-fit overflow-hidden rounded-md border">
          {THEMES.map(({ value, label }) => (
            <label
              key={value}
              className="has-checked:bg-foreground has-checked:text-background has-focus-visible:outline-ring cursor-pointer px-3 py-1.5 text-sm has-focus-visible:outline-2 has-focus-visible:-outline-offset-2"
            >
              <input
                type="radio"
                name="theme"
                className="sr-only"
                checked={theme === value}
                onChange={() => setTheme(value)}
              />
              {label}
            </label>
          ))}
        </div>
      </fieldset>
      <p className="text-muted-foreground">Provider, model, keys and backup settings are being built (#65).</p>
    </div>
  );
}
