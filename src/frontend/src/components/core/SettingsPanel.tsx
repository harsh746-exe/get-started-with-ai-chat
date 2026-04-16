import type { JSX } from "react";
import {
  Body1,
  Button,
  Caption1,
  Drawer,
  DrawerBody,
  DrawerHeader,
  DrawerHeaderTitle,
  Input,
  Label,
  Switch,
  Textarea,
} from "@fluentui/react-components";
import { Dismiss24Regular } from "@fluentui/react-icons";

import styles from "./SettingsPanel.module.css";
import { ThemePicker } from "./theme/ThemePicker";

export interface ISettingsPanelProps {
  isOpen: boolean;
  onOpenChange: (isOpen: boolean) => void;
  selectedModel?: string;
  availableModels?: string[];
  onSelectedModelChange?: (value: string) => void;
  webSearchEnabled?: boolean;
  onWebSearchEnabledChange?: (value: boolean) => void;
  mainContextDraft?: string;
  onMainContextChange?: (value: string) => void;
  onSaveMainContext?: () => void;
  isSavingMainContext?: boolean;
}

export function SettingsPanel({
  isOpen = false,
  onOpenChange,
  selectedModel = "",
  availableModels = [],
  onSelectedModelChange,
  webSearchEnabled = false,
  onWebSearchEnabledChange,
  mainContextDraft = "",
  onMainContextChange,
  onSaveMainContext,
  isSavingMainContext = false,
}: ISettingsPanelProps): JSX.Element {
  return (
    <Drawer
      className={styles.panel}
      onOpenChange={(_, { open }) => {
        onOpenChange(open);
      }}
      open={isOpen}
      position="end"
    >
      <DrawerHeader>
        <DrawerHeaderTitle
          action={
            <Button
              appearance="subtle"
              aria-label="Close settings"
              icon={<Dismiss24Regular />}
              onClick={() => {
                onOpenChange(false);
              }}
            />
          }
        >
          Settings
        </DrawerHeaderTitle>
      </DrawerHeader>

      <DrawerBody className={styles.content}>
        <section className={styles.section}>
          <Body1 className={styles.sectionTitle}>Appearance</Body1>
          <ThemePicker />
        </section>

        <section className={styles.section}>
          <Body1 className={styles.sectionTitle}>Model</Body1>
          <Caption1 className={styles.sectionDescription}>
            Choose the deployment used for chat responses.
          </Caption1>
          {availableModels.length > 0 && (
            <div className={styles.modelOptionRow}>
              {availableModels.map((modelName) => (
                <Button
                  appearance={modelName === selectedModel ? "primary" : "secondary"}
                  key={modelName}
                  onClick={() => {
                    onSelectedModelChange?.(modelName);
                  }}
                  size="small"
                >
                  {modelName}
                </Button>
              ))}
            </div>
          )}
          <Label htmlFor="ModelInput">Deployment name</Label>
          <Input
            id="ModelInput"
            onChange={(_, data) => {
              onSelectedModelChange?.(data.value);
            }}
            placeholder="e.g. gpt-4.1 or claude-opus-4-6"
            value={selectedModel}
          />
        </section>

        <section className={styles.section}>
          <Body1 className={styles.sectionTitle}>Tools</Body1>
          <Caption1 className={styles.sectionDescription}>
            Allow Claude to browse the web for current information and cite sources.
          </Caption1>
          <Caption1 className={styles.sectionDescription}>
            Enabling this will automatically switch to a Claude model when available.
          </Caption1>
          <div className={styles.toggleRow}>
            <Label htmlFor="WebSearchToggle">Web search</Label>
            <Switch
              checked={webSearchEnabled}
              id="WebSearchToggle"
              onChange={(_, data) => {
                onWebSearchEnabledChange?.(data.checked);
              }}
            />
          </div>
        </section>

        <section className={styles.section}>
          <Body1 className={styles.sectionTitle}>Advanced Context</Body1>
          <Caption1 className={styles.sectionDescription}>
            Pinned instructions for this thread. They are included in every response.
          </Caption1>
          <Label htmlFor="MainContextTextarea">Pinned instructions</Label>
          <Textarea
            id="MainContextTextarea"
            onChange={(_, data) => {
              onMainContextChange?.(data.value);
            }}
            placeholder="Add policies, tone, or project constraints for this thread"
            resize="vertical"
            rows={6}
            value={mainContextDraft}
          />
          <div className={styles.actionRow}>
            <Button
              appearance="primary"
              disabled={isSavingMainContext || !onSaveMainContext}
              onClick={() => {
                onSaveMainContext?.();
              }}
            >
              {isSavingMainContext ? "Saving..." : "Save context"}
            </Button>
          </div>
        </section>
      </DrawerBody>
    </Drawer>
  );
}
