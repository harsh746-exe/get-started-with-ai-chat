import { Button, Caption1, Spinner } from "@fluentui/react-components";
import { bundleIcon, EditFilled, EditRegular } from "@fluentui/react-icons";
import { Suspense } from "react";

import { useFormatTimestamp } from "./hooks/useFormatTimestamp";
import { IUserMessageProps } from "./chatbot/types";
import { Markdown } from "../core/Markdown";

import styles from "./UserMessage.module.css";

const EditIcon = bundleIcon(EditFilled, EditRegular);

export function UserMessage({ message, onEditMessage }: IUserMessageProps): JSX.Element {
  const formatTimestamp = useFormatTimestamp();
  const formattedTime = message.more?.time ? formatTimestamp(new Date(message.more.time)) : "";

  return (
    <article className={styles.userMessageContainer} id={`msg-${message.id}`}>
      <header className={styles.userMessageHeader}>
        <div className={styles.userInfo}>
          <span className={styles.userAvatar}>You</span>
          {formattedTime && <Caption1 className={styles.timestamp}>{formattedTime}</Caption1>}
        </div>

        <Button
          appearance="subtle"
          aria-label="Edit message"
          className={styles.editButton}
          icon={<EditIcon aria-hidden={true} />}
          onClick={() => {
            onEditMessage(message.id);
          }}
          size="small"
        />
      </header>

      <div className={styles.messageContent}>
        <Suspense fallback={<Spinner size="small" />}>
          <Markdown content={message.content} />
        </Suspense>
      </div>

      {message.message_files && message.message_files.length > 0 && (
        <div className={styles.attachments}>
          {message.message_files.map((file) => (
            <div className={styles.attachment} key={file.id}>
              <span className={styles.attachmentName}>{file.name}</span>
            </div>
          ))}
        </div>
      )}
    </article>
  );
}
