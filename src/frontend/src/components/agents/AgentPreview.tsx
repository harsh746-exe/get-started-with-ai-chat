import { ReactNode, useEffect, useMemo, useState } from "react";
import {
  Body1,
  Button,
  Caption1,
  Menu,
  MenuItem,
  MenuList,
  MenuPopover,
  MenuTrigger,
  Spinner,
  Title2,
} from "@fluentui/react-components";
import {
  ChatRegular,
  MoreHorizontalRegular,
  WeatherMoonRegular,
  WeatherSunnyRegular,
} from "@fluentui/react-icons";

import { AgentIcon } from "./AgentIcon";
import { SettingsPanel } from "../core/SettingsPanel";
import { AgentPreviewChatBot } from "./AgentPreviewChatBot";
import { IChatItem, IFileEntity, IThreadSummary } from "./chatbot/types";
import { useThemeContext } from "../core/theme/ThemeContext";

import styles from "./AgentPreview.module.css";

const MODEL_STORAGE_KEY = "reli-chat-selected-model";
const WEB_SEARCH_STORAGE_KEY = "reli-chat-web-search-enabled";

interface IAgent {
  id: string;
  object: string;
  created_at: number;
  name: string;
  description?: string | null;
  model: string;
  instructions?: string;
  tools?: Array<{ type: string }>;
  top_p?: number;
  temperature?: number;
  tool_resources?: {
    file_search?: {
      vector_store_ids?: string[];
    };
    [key: string]: any;
  };
  metadata?: Record<string, any>;
  response_format?: "auto" | string;
}

interface IAgentPreviewProps {
  resourceId: string;
  agentDetails: IAgent;
}

interface IThreadMessagesResponse {
  thread: {
    id: string;
    title: string;
    main_context: string;
  };
  messages: Array<{
    id: string;
    role: "user" | "assistant";
    content: string;
    annotations?: any[];
    created_at?: string;
  }>;
  attachments: Array<{
    id: string;
    name: string;
    type: string;
    size: number;
    status: string;
  }>;
}

interface IModelListResponse {
  default_model: string;
  available_models: string[];
}

export function AgentPreview({ agentDetails }: IAgentPreviewProps): ReactNode {
  const { savedTheme, setTheme } = useThemeContext();

  const [isSettingsPanelOpen, setIsSettingsPanelOpen] = useState(false);
  const [messageList, setMessageList] = useState<IChatItem[]>([]);
  const [isResponding, setIsResponding] = useState(false);
  const [threads, setThreads] = useState<IThreadSummary[]>([]);
  const [selectedThreadId, setSelectedThreadId] = useState<string | null>(null);
  const [attachments, setAttachments] = useState<IFileEntity[]>([]);
  const [mainContextDraft, setMainContextDraft] = useState("");
  const [availableModels, setAvailableModels] = useState<string[]>([]);
  const [selectedModel, setSelectedModel] = useState("");
  const [isWebSearchEnabled, setIsWebSearchEnabled] = useState(false);
  const [isSavingMainContext, setIsSavingMainContext] = useState(false);
  const [isLoadingThread, setIsLoadingThread] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [isSidebarCollapsed, setIsSidebarCollapsed] = useState(false);

  useEffect(() => {
    void initializeThreads();
  }, []);

  useEffect(() => {
    const loadModels = async () => {
      const storedModel = window.localStorage.getItem(MODEL_STORAGE_KEY)?.trim() ?? "";
      try {
        const response = await fetch("/api/models", {
          credentials: "include",
        });
        if (!response.ok) {
          throw new Error(`Failed to load models (${response.status})`);
        }

        const data: IModelListResponse = await response.json();
        const options = Array.from(
          new Set(
            [data.default_model, ...(data.available_models ?? []), storedModel]
              .map((modelName) => modelName?.trim())
              .filter((modelName): modelName is string => Boolean(modelName)),
          ),
        );

        setAvailableModels(options);
        setSelectedModel(storedModel || data.default_model || options[0] || "");
      } catch {
        const fallbackModel = storedModel || agentDetails.model || "";
        setAvailableModels(fallbackModel ? [fallbackModel] : []);
        setSelectedModel(fallbackModel);
      }
    };

    void loadModels();
  }, [agentDetails.model]);

  useEffect(() => {
    const normalized = selectedModel.trim();
    if (!normalized) {
      return;
    }
    window.localStorage.setItem(MODEL_STORAGE_KEY, normalized);
  }, [selectedModel]);

  useEffect(() => {
    const stored = window.localStorage.getItem(WEB_SEARCH_STORAGE_KEY);
    if (stored === null) {
      return;
    }
    setIsWebSearchEnabled(stored === "true");
  }, []);

  useEffect(() => {
    window.localStorage.setItem(WEB_SEARCH_STORAGE_KEY, isWebSearchEnabled ? "true" : "false");
  }, [isWebSearchEnabled]);

  useEffect(() => {
    if (!isWebSearchEnabled) {
      return;
    }
    if (selectedModel.trim().startsWith("claude-")) {
      return;
    }
    const claudeModel = availableModels.find((modelName) => modelName.startsWith("claude-"));
    if (!claudeModel) {
      return;
    }
    setSelectedModel(claudeModel);
  }, [availableModels, isWebSearchEnabled, selectedModel]);

  const initializeThreads = async () => {
    try {
      setIsLoadingThread(true);
      const fetchedThreads = await fetchThreads();
      if (fetchedThreads.length === 0) {
        const created = await createThread();
        setThreads([created]);
        setSelectedThreadId(created.id);
        await loadThreadData(created.id);
      } else {
        setThreads(fetchedThreads);
        const first = fetchedThreads[0];
        setSelectedThreadId(first.id);
        await loadThreadData(first.id);
      }
    } catch (error: any) {
      setLoadError(error.message ?? "Failed to initialize threads");
    } finally {
      setIsLoadingThread(false);
    }
  };

  const fetchThreads = async (): Promise<IThreadSummary[]> => {
    const response = await fetch("/api/threads", {
      credentials: "include",
    });
    if (!response.ok) {
      throw new Error(`Failed to load threads (${response.status})`);
    }
    const data = await response.json();
    return data.threads ?? [];
  };

  const createThread = async (): Promise<IThreadSummary> => {
    const response = await fetch("/api/threads", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({}),
      credentials: "include",
    });
    if (!response.ok) {
      throw new Error(`Failed to create thread (${response.status})`);
    }
    const data = await response.json();
    return data.thread;
  };

  const loadThreadData = async (threadId: string) => {
    setIsLoadingThread(true);
    setLoadError(null);
    try {
      const response = await fetch(`/api/threads/${threadId}/messages`, {
        credentials: "include",
      });
      if (!response.ok) {
        throw new Error(`Failed to load thread (${response.status})`);
      }

      const data: IThreadMessagesResponse = await response.json();
      const mappedMessages: IChatItem[] = data.messages.map((message) => ({
        id: message.id,
        content: message.content,
        role: message.role,
        isAnswer: message.role === "assistant",
        annotations: message.annotations ?? [],
        more: { time: message.created_at },
      }));
      const mappedAttachments: IFileEntity[] = data.attachments.map((attachment) => ({
        id: attachment.id,
        name: attachment.name,
        type: attachment.type,
        size: attachment.size,
        status: attachment.status as IFileEntity["status"],
      }));

      setMessageList(mappedMessages);
      setAttachments(mappedAttachments);
      setMainContextDraft(data.thread.main_context ?? "");
    } catch (error: any) {
      setLoadError(error.message ?? "Failed to load thread data");
      setMessageList([]);
      setAttachments([]);
      setMainContextDraft("");
    } finally {
      setIsLoadingThread(false);
    }
  };

  const handleCreateNewThread = async () => {
    try {
      const created = await createThread();
      setThreads((prev) => [created, ...prev]);
      setSelectedThreadId(created.id);
      await loadThreadData(created.id);
    } catch (error: any) {
      setLoadError(error.message ?? "Failed to create thread");
    }
  };

  const handleThreadChange = async (threadId: string) => {
    setSelectedThreadId(threadId);
    await loadThreadData(threadId);
  };

  const handleDeleteThread = async (threadId?: string) => {
    const targetThreadId = threadId ?? selectedThreadId;
    if (!targetThreadId) {
      return;
    }

    try {
      const response = await fetch(`/api/threads/${targetThreadId}`, {
        method: "DELETE",
        credentials: "include",
      });
      if (!response.ok) {
        throw new Error(`Failed to delete thread (${response.status})`);
      }

      const refreshed = await fetchThreads();
      if (refreshed.length === 0) {
        const created = await createThread();
        setThreads([created]);
        setSelectedThreadId(created.id);
        await loadThreadData(created.id);
        return;
      }

      setThreads(refreshed);
      const preferredThreadId =
        selectedThreadId && selectedThreadId !== targetThreadId ? selectedThreadId : refreshed[0].id;
      setSelectedThreadId(preferredThreadId);
      await loadThreadData(preferredThreadId);
    } catch (error: any) {
      setLoadError(error.message ?? "Failed to delete thread");
    }
  };

  const updateThread = async (
    threadId: string,
    payload: { title?: string; main_context?: string },
  ): Promise<IThreadSummary> => {
    const response = await fetch(`/api/threads/${threadId}`, {
      method: "PATCH",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify(payload),
      credentials: "include",
    });
    if (!response.ok) {
      throw new Error(`Failed to update thread (${response.status})`);
    }
    const data = await response.json();
    return data.thread;
  };

  const handleRenameThread = async (thread: IThreadSummary) => {
    const renameValue = window.prompt("Rename chat", thread.title);
    const nextTitle = renameValue?.trim();
    if (!nextTitle || nextTitle === thread.title) {
      return;
    }

    try {
      const updatedThread = await updateThread(thread.id, { title: nextTitle });
      setThreads((prev) =>
        prev.map((item) => (item.id === updatedThread.id ? { ...item, ...updatedThread } : item)),
      );
    } catch (error: any) {
      setLoadError(error.message ?? "Failed to rename thread");
    }
  };

  const saveMainContext = async () => {
    if (!selectedThreadId) {
      return;
    }
    setIsSavingMainContext(true);
    try {
      const updatedThread = await updateThread(selectedThreadId, { main_context: mainContextDraft });
      setThreads((prev) =>
        prev.map((item) => (item.id === updatedThread.id ? { ...item, ...updatedThread } : item)),
      );
    } catch (error: any) {
      setLoadError(error.message ?? "Failed to save main context");
    } finally {
      setIsSavingMainContext(false);
    }
  };

  const uploadFiles = async (threadId: string, files: File[]) => {
    if (!files.length) {
      return [] as IFileEntity[];
    }

    const formData = new FormData();
    files.forEach((file) => {
      formData.append("files", file);
    });

    const response = await fetch(`/api/threads/${threadId}/attachments`, {
      method: "POST",
      body: formData,
      credentials: "include",
    });

    if (!response.ok) {
      const errorText = await response.text();
      throw new Error(errorText || `Failed to upload attachments (${response.status})`);
    }

    const data = await response.json();
    const mappedAttachments: IFileEntity[] = (data.attachments ?? []).map((attachment: any) => ({
      id: attachment.id,
      name: attachment.name,
      type: attachment.type,
      size: attachment.size,
      status: attachment.status,
    }));
    setAttachments(mappedAttachments);

    return mappedAttachments;
  };

  const deleteAttachment = async (attachmentId: string) => {
    const response = await fetch(`/api/attachments/${attachmentId}`, {
      method: "DELETE",
      credentials: "include",
    });
    if (!response.ok) {
      const errorText = await response.text();
      throw new Error(errorText || `Failed to delete attachment (${response.status})`);
    }
    setAttachments((prev) => prev.filter((attachment) => attachment.id !== attachmentId));
  };

  const onSend = async (message: string, files: File[]) => {
    if (!selectedThreadId) {
      return;
    }
    setLoadError(null);

    let userMessageFiles: IFileEntity[] = [];
    if (files.length > 0) {
      try {
        const uploaded = await uploadFiles(selectedThreadId, files);
        const uploadedByName = new Map(uploaded.map((item) => [item.name, item]));
        userMessageFiles = files.map((file, index) => {
          const matched = uploadedByName.get(file.name);
          return {
            id: matched?.id ?? `temp-${Date.now()}-${index}`,
            name: file.name,
            type: file.type,
            size: file.size,
            status: matched?.status ?? "processed",
          };
        });
      } catch (error: any) {
        setLoadError(error.message ?? "Attachment upload failed");
        return;
      }
    }

    const userMessage: IChatItem = {
      id: `user-${Date.now()}`,
      content: message,
      role: "user",
      isAnswer: false,
      message_files: userMessageFiles,
      more: { time: new Date().toISOString() },
    };

    setMessageList((prev) => [...prev, userMessage]);

    try {
      setIsResponding(true);
      const modelOverride = selectedModel.trim();
      const response = await fetch("/chat", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          thread_id: selectedThreadId,
          message,
          ...(modelOverride ? { model: modelOverride } : {}),
          web_search: isWebSearchEnabled,
        }),
        credentials: "include",
      });

      if (!response.ok) {
        const errorText = await response.text();
        throw new Error(errorText || `Chat request failed (${response.status})`);
      }

      if (!response.body) {
        throw new Error("ReadableStream not supported or response.body is null");
      }

      handleMessages(response.body);
    } catch (error: any) {
      setIsResponding(false);
      setLoadError(error.message ?? "Chat request failed");
    }
  };

  const handleMessages = (stream: ReadableStream<Uint8Array<ArrayBufferLike>>) => {
    let chatItem: IChatItem | null = null;
    let accumulatedContent = "";
    let isStreaming = true;
    let buffer = "";

    const reader = stream.getReader();
    const decoder = new TextDecoder();

    const readStream = async () => {
      while (true) {
        const { done, value } = await reader.read();
        if (done) {
          break;
        }

        const textChunk = decoder.decode(value, { stream: true });
        buffer += textChunk;
        let boundary = buffer.indexOf("\n");

        while (boundary !== -1) {
          const chunk = buffer.slice(0, boundary).trim();
          buffer = buffer.slice(boundary + 1);

          if (chunk.startsWith("data: ")) {
            const jsonStr = chunk.slice(6);
            let data;
            try {
              data = JSON.parse(jsonStr);
            } catch {
              boundary = buffer.indexOf("\n");
              continue;
            }

            if (data.type === "stream_end") {
              setIsResponding(false);
              break;
            }

            if (!chatItem) {
              chatItem = createAssistantMessage();
            }

            if (data.type === "completed_message") {
              clearAssistantMessage(chatItem);
              accumulatedContent = data.content;
              isStreaming = false;
              if (Array.isArray(data.annotations)) {
                chatItem.annotations = data.annotations;
              }
              setIsResponding(false);
            } else if (data.type === "message") {
              accumulatedContent += data.content;
            }

            appendAssistantMessage(chatItem, accumulatedContent, isStreaming);
          }

          boundary = buffer.indexOf("\n");
        }
      }
    };

    readStream().catch((error) => {
      setIsResponding(false);
      setLoadError(error.message ?? "Stream reading failed");
    });
  };

  const createAssistantMessage = (): IChatItem => {
    const item: IChatItem = {
      id: crypto.randomUUID(),
      content: "",
      role: "assistant",
      isAnswer: true,
      annotations: [],
      more: { time: new Date().toISOString() },
    };
    setMessageList((prev) => [...prev, item]);
    return item;
  };

  const appendAssistantMessage = (
    chatItem: IChatItem,
    accumulatedContent: string,
    isStreaming: boolean,
  ) => {
    chatItem.content = accumulatedContent;
    setMessageList((prev) => [...prev.slice(0, -1), { ...chatItem }]);

    if (!isStreaming) {
      requestAnimationFrame(() => {
        const lastChild = document.getElementById(`msg-${chatItem.id}`);
        if (lastChild) {
          lastChild.scrollIntoView({ behavior: "smooth", block: "end" });
        }
      });
    }
  };

  const clearAssistantMessage = (chatItem: IChatItem) => {
    chatItem.content = "";
  };

  const chatContext = useMemo(
    () => ({
      messageList,
      isResponding,
      onSend,
    }),
    [messageList, isResponding, onSend],
  );

  const quickPrompts = [
    "Summarize this thread in 5 concise bullets.",
    "Create a project status update from this chat.",
    "List action items, owners, and due dates from this discussion.",
  ];

  const getRelativeThreadLabel = (isoDate?: string) => {
    if (!isoDate) {
      return "Updated recently";
    }
    const updated = new Date(isoDate).getTime();
    const now = Date.now();
    const minutes = Math.max(1, Math.floor((now - updated) / 60000));
    if (minutes < 60) {
      return `${minutes}m ago`;
    }
    const hours = Math.floor(minutes / 60);
    if (hours < 24) {
      return `${hours}h ago`;
    }
    const days = Math.floor(hours / 24);
    return `${days}d ago`;
  };
  const isDarkMode = savedTheme === "Dark";

  return (
    <div className={styles.container}>
      <div className={`${styles.mainLayout} ${isSidebarCollapsed ? styles.mainLayoutCollapsed : ""}`}>
        <aside className={isSidebarCollapsed ? styles.sidebarCollapsed : styles.sidebar}>
          <div className={styles.brandBlock}>
            <AgentIcon alt="RELI Chat" iconClassName={styles.brandIcon} iconName={agentDetails.metadata?.logo} />
            {!isSidebarCollapsed && (
              <div>
                <Body1 className={styles.brandTitle}>RELI Chat</Body1>
                <Caption1 className={styles.brandSubtitle}>Internal AI workspace</Caption1>
              </div>
            )}
            <Button
              appearance="subtle"
              className={styles.collapseButton}
              onClick={() => {
                setIsSidebarCollapsed((prev) => !prev);
              }}
              size="small"
            >
              {isSidebarCollapsed ? "Expand" : "Collapse"}
            </Button>
          </div>

          <div className={styles.sidebarActions}>
            <Button
              appearance="primary"
              icon={<ChatRegular aria-hidden={true} />}
              onClick={() => {
                void handleCreateNewThread();
              }}
            >
              {isSidebarCollapsed ? "New" : "New chat"}
            </Button>
          </div>

          <div className={styles.threadList}>
            {threads.map((thread) => {
              const isSelected = thread.id === selectedThreadId;
              return (
                <div className={isSelected ? styles.threadCardActive : styles.threadCard} key={thread.id}>
                  <div className={styles.threadRow}>
                    <button
                      className={isSelected ? styles.threadItemActive : styles.threadItem}
                      onClick={() => {
                        void handleThreadChange(thread.id);
                      }}
                      title={thread.title}
                      type="button"
                    >
                      <div className={styles.threadTitle}>
                        {isSidebarCollapsed ? thread.title.slice(0, 2).toUpperCase() : thread.title}
                      </div>
                      {!isSidebarCollapsed && (
                        <div className={styles.threadMeta}>
                          <span>{getRelativeThreadLabel(thread.updated_at)}</span>
                          <span>{thread.attachment_count} files</span>
                        </div>
                      )}
                    </button>

                    {!isSidebarCollapsed && (
                      <Menu positioning="below-end">
                        <MenuTrigger disableButtonEnhancement={true}>
                          <Button
                            appearance="subtle"
                            aria-label={`Thread options for ${thread.title}`}
                            className={styles.threadMenuButton}
                            icon={<MoreHorizontalRegular />}
                            size="small"
                          />
                        </MenuTrigger>
                        <MenuPopover>
                          <MenuList>
                            <MenuItem
                              onClick={() => {
                                void handleRenameThread(thread);
                              }}
                            >
                              Rename
                            </MenuItem>
                            <MenuItem
                              onClick={() => {
                                void handleDeleteThread(thread.id);
                              }}
                            >
                              Delete
                            </MenuItem>
                          </MenuList>
                        </MenuPopover>
                      </Menu>
                    )}
                  </div>
                </div>
              );
            })}
          </div>

          <div className={styles.sidebarFooter}>
            <div className={styles.sidebarBottomActions}>
              <Button
                appearance="subtle"
                onClick={() => {
                  setIsSettingsPanelOpen(true);
                }}
                size="small"
              >
                {isSidebarCollapsed ? "S" : "Settings"}
              </Button>
            </div>
          </div>
        </aside>

        <section className={styles.mainPanel}>
          <div className={styles.topBar}>
            <div className={styles.leftSection}>
              <AgentIcon alt="RELI Chat" iconClassName={styles.agentIcon} iconName={agentDetails.metadata?.logo} />
              <Body1 className={styles.agentName}>RELI Chat</Body1>
              {selectedModel.trim() && <Caption1 className={styles.contextPill}>Model: {selectedModel.trim()}</Caption1>}
              {isWebSearchEnabled && <Caption1 className={styles.contextPill}>Web search on</Caption1>}
              {mainContextDraft.trim() && <Caption1 className={styles.contextPill}>Advanced instructions active</Caption1>}
            </div>
            <div className={styles.rightSection}>
              <Button
                appearance="subtle"
                aria-label={isDarkMode ? "Switch to light mode" : "Switch to dark mode"}
                icon={isDarkMode ? <WeatherMoonRegular /> : <WeatherSunnyRegular />}
                onClick={() => {
                  setTheme(isDarkMode ? "Light" : "Dark");
                }}
                size="small"
              >
                {isDarkMode ? "Dark" : "Light"}
              </Button>
            </div>
          </div>

          {attachments.length > 0 && (
            <div className={styles.attachmentBar}>
              {attachments.map((attachment) => (
                <div className={styles.attachmentChip} key={attachment.id}>
                  <span>{attachment.name}</span>
                  <span className={styles.attachmentStatus}>{attachment.status ?? "processed"}</span>
                  <button
                    className={styles.removeAttachmentButton}
                    onClick={() => {
                      void deleteAttachment(attachment.id);
                    }}
                    title="Remove attachment"
                    type="button"
                  >
                    ×
                  </button>
                </div>
              ))}
            </div>
          )}

          {loadError && <div className={styles.errorBanner}>{loadError}</div>}

          <div className={styles.content}>
            {isLoadingThread ? (
              <div className={styles.loadingContainer}>
                <Spinner label="Loading thread..." size="medium" />
              </div>
            ) : (
              <>
                {messageList.length === 0 && (
                  <div className={styles.emptyChatContainer}>
                    <AgentIcon alt="RELI Chat" iconClassName={styles.emptyStateAgentIcon} iconName={agentDetails.metadata?.logo} />
                    <Caption1 className={styles.agentName}>RELI Chat</Caption1>
                    <Title2>How can I help today?</Title2>
                    <div className={styles.quickPromptRow}>
                      {quickPrompts.map((prompt) => (
                        <button
                          className={styles.quickPromptButton}
                          key={prompt}
                          onClick={() => {
                            void onSend(prompt, []);
                          }}
                          type="button"
                        >
                          {prompt}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                <AgentPreviewChatBot agentName={agentDetails.name} agentLogo={agentDetails.metadata?.logo} chatContext={chatContext} />
              </>
            )}
          </div>
        </section>
      </div>

      <SettingsPanel
        availableModels={availableModels}
        isOpen={isSettingsPanelOpen}
        isSavingMainContext={isSavingMainContext}
        mainContextDraft={mainContextDraft}
        onMainContextChange={setMainContextDraft}
        onOpenChange={setIsSettingsPanelOpen}
        onSelectedModelChange={setSelectedModel}
        onWebSearchEnabledChange={setIsWebSearchEnabled}
        onSaveMainContext={() => {
          void saveMainContext();
        }}
        selectedModel={selectedModel}
        webSearchEnabled={isWebSearchEnabled}
      />
    </div>
  );
}
