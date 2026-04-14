import React, { useEffect, useMemo, useRef, useState } from "react";
import clsx from "clsx";

import { AssistantMessage } from "./AssistantMessage";
import { UserMessage } from "./UserMessage";
import { ChatInput } from "./chatbot/ChatInput";
import { AgentPreviewChatBotProps } from "./chatbot/types";

import styles from "./AgentPreviewChatBot.module.css";

export function AgentPreviewChatBot({
  agentName,
  agentLogo,
  chatContext,
}: AgentPreviewChatBotProps): React.JSX.Element {
  const [currentUserMessage, setCurrentUserMessage] = useState<string | undefined>();
  const messageCanvasRef = useRef<HTMLDivElement>(null);

  const messageListFromChatContext = useMemo(
    () => chatContext.messageList ?? [],
    [chatContext.messageList],
  );

  const lastMessageContent = messageListFromChatContext[messageListFromChatContext.length - 1]?.content ?? "";

  useEffect(() => {
    if (!messageCanvasRef.current) {
      return;
    }

    messageCanvasRef.current.scrollTo({
      top: messageCanvasRef.current.scrollHeight,
      behavior: "smooth",
    });
  }, [messageListFromChatContext.length, lastMessageContent, chatContext.isResponding]);

  const onEditMessage = (messageId: string) => {
    const selectedMessage = messageListFromChatContext.find(
      (message) => !message.isAnswer && message.id === messageId,
    )?.content;
    setCurrentUserMessage(selectedMessage);
  };

  const isEmpty = messageListFromChatContext.length === 0;

  return (
    <div className={styles.chatContainer}>
      <div
        className={clsx(styles.messageCanvas, isEmpty && styles.messageCanvasEmpty)}
        ref={messageCanvasRef}
      >
        {messageListFromChatContext.map((message, index, messageList) =>
          message.isAnswer ? (
            <AssistantMessage
              key={message.id}
              agentLogo={agentLogo}
              agentName={agentName}
              loadingState={index === messageList.length - 1 && chatContext.isResponding ? "loading" : "none"}
              message={message}
            />
          ) : (
            <UserMessage key={message.id} message={message} onEditMessage={onEditMessage} />
          ),
        )}
      </div>

      <div className={styles.inputContainer}>
        <ChatInput
          currentUserMessage={currentUserMessage}
          isGenerating={chatContext.isResponding}
          onSubmit={chatContext.onSend}
        />
      </div>
    </div>
  );
}
