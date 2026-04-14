import { Button, Caption1, Spinner } from "@fluentui/react-components";
import {
  bundleIcon,
  CheckmarkRegular,
  CopyRegular,
  DeleteFilled,
  DeleteRegular,
} from "@fluentui/react-icons";
import copy from "copy-to-clipboard";
import { Suspense, useEffect, useState } from "react";

import { Markdown } from "../core/Markdown";
import { UsageInfo } from "./UsageInfo";
import { IAssistantMessageProps } from "./chatbot/types";

import styles from "./AssistantMessage.module.css";
import { AgentIcon } from "./AgentIcon";

const DeleteIcon = bundleIcon(DeleteFilled, DeleteRegular);
const CopyIcon = bundleIcon(CheckmarkRegular, CopyRegular);

const toCitationLabel = (annotation: any, index: number): string => {
  const source = annotation?.file_name || annotation?.source || annotation?.text;
  if (typeof source === "string" && source.trim() !== "") {
    return source;
  }
  return `Source ${index + 1}`;
};

export function AssistantMessage({
  message,
  agentLogo,
  loadingState,
  agentName,
  showUsageInfo,
  onDelete,
}: IAssistantMessageProps): React.JSX.Element {
  const hasAnnotations = Array.isArray(message.annotations) && message.annotations.length > 0;
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) {
      return;
    }
    const timeout = window.setTimeout(() => {
      setCopied(false);
    }, 1200);
    return () => {
      window.clearTimeout(timeout);
    };
  }, [copied]);

  return (
    <article className={styles.assistantMessageContainer} id={`msg-${message.id}`}>
      <header className={styles.messageHeader}>
        <div className={styles.avatarAndName}>
          <div className={styles.avatar}>
            <AgentIcon alt="Assistant" iconName={agentLogo} />
          </div>
          <span className={styles.botName}>{agentName ?? "RELI Chat"}</span>
        </div>

        <div className={styles.messageActions}>
          <Button
            appearance="subtle"
            aria-label="Copy response"
            className={styles.copyButton}
            icon={<CopyIcon />}
            onClick={() => {
              copy(message.content);
              setCopied(true);
            }}
            size="small"
          >
            {copied ? "Copied" : "Copy"}
          </Button>
          {onDelete && message.usageInfo && (
            <Button
              appearance="subtle"
              aria-label="Delete message"
              className={styles.deleteButton}
              icon={<DeleteIcon />}
              onClick={() => {
                void onDelete(message.id);
              }}
              size="small"
            />
          )}
        </div>
      </header>

      <div className={styles.messageContent}>
        {loadingState === "loading" && message.content.trim() === "" ? (
          <div className={styles.loadingRow}>
            <Spinner size="tiny" />
            <Caption1>Thinking...</Caption1>
          </div>
        ) : (
          <Suspense fallback={<Spinner size="small" />}>
            <Markdown content={message.content} />
          </Suspense>
        )}
      </div>

      {hasAnnotations && (
        <div className={styles.references}>
          <Caption1 className={styles.referencesLabel}>Sources</Caption1>
          <div className={styles.referenceList}>
            {message.annotations?.map((annotation, index) => {
              const sourceLabel = toCitationLabel(annotation, index);
              const sourceUrl =
                typeof annotation?.url === "string" && annotation.url.trim().length > 0
                  ? annotation.url.trim()
                  : null;

              if (sourceUrl) {
                return (
                  <a
                    className={styles.referenceLink}
                    href={sourceUrl}
                    key={`${message.id}-source-${index.toString()}`}
                    rel="noopener noreferrer"
                    target="_blank"
                  >
                    {sourceLabel}
                  </a>
                );
              }

              return (
                <span className={styles.reference} key={`${message.id}-source-${index.toString()}`}>
                  {sourceLabel}
                </span>
              );
            })}
          </div>
        </div>
      )}

      {showUsageInfo && message.usageInfo && (
        <div className={styles.usageInfo}>
          <UsageInfo duration={message.duration} info={message.usageInfo} />
        </div>
      )}

      <Caption1 className={styles.disclaimer}>AI-generated content may be incorrect.</Caption1>
    </article>
  );
}
