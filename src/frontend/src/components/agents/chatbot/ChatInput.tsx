import React, { useEffect, useRef, useState } from "react";
import { Button } from "@fluentui/react-components";
import { AttachRegular, SendRegular } from "@fluentui/react-icons";

import { ChatInputProps } from "./types";
import styles from "./ChatInput.module.css";

const ACCEPTED_EXTENSIONS = ".txt,.md,.csv,.json,.pdf,.docx,.pptx,.xlsx";

export const ChatInput: React.FC<ChatInputProps> = ({
  onSubmit,
  isGenerating,
  currentUserMessage,
}) => {
  const [inputText, setInputText] = useState<string>("");
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const textAreaRef = useRef<HTMLTextAreaElement>(null);

  const resizeTextarea = () => {
    const textarea = textAreaRef.current;
    if (!textarea) {
      return;
    }
    textarea.style.height = "0px";
    const nextHeight = Math.min(textarea.scrollHeight, 160);
    textarea.style.height = `${nextHeight}px`;
  };

  useEffect(() => {
    if (currentUserMessage !== undefined) {
      setInputText(currentUserMessage ?? "");
      textAreaRef.current?.focus();
    }
  }, [currentUserMessage]);

  useEffect(() => {
    resizeTextarea();
  }, [inputText]);

  const addFiles = (files: File[]) => {
    if (!files.length) {
      return;
    }

    setSelectedFiles((prev) => {
      const existing = new Set(prev.map((file) => `${file.name}:${file.size}`));
      const unique = files.filter((file) => !existing.has(`${file.name}:${file.size}`));
      return [...prev, ...unique];
    });
  };

  const onMessageSend = () => {
    const trimmed = inputText.trim();
    if (!trimmed || isGenerating) {
      return;
    }

    onSubmit(trimmed, selectedFiles);
    setInputText("");
    setSelectedFiles([]);

    if (fileInputRef.current) {
      fileInputRef.current.value = "";
    }
  };

  return (
    <div
      className={styles.chatInputContainer}
      onDragOver={(event) => {
        event.preventDefault();
      }}
      onDrop={(event) => {
        event.preventDefault();
        const files = Array.from(event.dataTransfer.files || []);
        addFiles(files);
      }}
    >
      {selectedFiles.length > 0 && (
        <div className={styles.filesRow}>
          {selectedFiles.map((file, index) => (
            <div className={styles.fileChip} key={`${file.name}-${file.size}-${index}`}>
              <span className={styles.fileName}>{file.name}</span>
              <button
                aria-label={`Remove ${file.name}`}
                className={styles.removeFileButton}
                onClick={() => {
                  setSelectedFiles((prev) => prev.filter((_, fileIndex) => fileIndex !== index));
                }}
                type="button"
              >
                ×
              </button>
            </div>
          ))}
        </div>
      )}

      <div className={styles.composerRow}>
        <Button
          appearance="subtle"
          aria-label="Attach files"
          className={styles.attachInlineButton}
          disabled={isGenerating}
          icon={<AttachRegular />}
          onClick={() => {
            fileInputRef.current?.click();
          }}
          size="small"
        />

        <textarea
          className={styles.promptTextarea}
          disabled={isGenerating}
          onChange={(event) => {
            setInputText(event.target.value);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              onMessageSend();
            }
          }}
          placeholder="Message RELI Chat"
          ref={textAreaRef}
          rows={1}
          value={inputText}
        />

        <Button
          appearance="primary"
          aria-label="Send message"
          className={styles.sendButton}
          disabled={isGenerating || inputText.trim() === ""}
          icon={<SendRegular />}
          onClick={onMessageSend}
        />
      </div>

      <input
        accept={ACCEPTED_EXTENSIONS}
        multiple
        onChange={(event) => {
          const files = Array.from(event.target.files || []);
          addFiles(files);
        }}
        ref={fileInputRef}
        style={{ display: "none" }}
        type="file"
      />
    </div>
  );
};

export default ChatInput;
