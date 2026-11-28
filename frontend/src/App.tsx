import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react"
import { Bot, LoaderCircle, MessageCircle, Plus, Send, Sparkles, User } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"

type ChatMessage = {
  role: "user" | "assistant"
  content: string
}

type HealthInfo = {
  model: string
  bot_name: string
}

const suggestions = [
  "Explain a topic in simple terms",
  "Help me brainstorm an idea",
  "What can you help me with?",
]

export function App() {
  // Keep chat history in this page only; a refresh starts a new conversation.
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [draft, setDraft] = useState("")
  const [isSending, setIsSending] = useState(false)
  const [error, setError] = useState("")
  const [healthInfo, setHealthInfo] = useState<HealthInfo | null>(null)
  const [isHealthLoading, setIsHealthLoading] = useState(true)
  const bottomRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    // Read the deployed model and bot name from the lightweight health endpoint.
    fetch("/api/health")
      .then((response) => {
        if (!response.ok) throw new Error("Health check failed")
        return response.json() as Promise<Partial<HealthInfo>>
      })
      .then((data) => {
        if (data.model && data.bot_name) {
          setHealthInfo({ model: data.model, bot_name: data.bot_name })
        }
      })
      .catch(() => setHealthInfo(null))
      .finally(() => setIsHealthLoading(false))
  }, [])

  useEffect(() => {
    // Keep the browser tab title in sync with configured bot branding.
    document.title = healthInfo?.bot_name ?? "Shanks Bot"
  }, [healthInfo])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" })
  }, [messages, isSending])

  async function sendMessage(text = draft) {
    const content = text.trim()
    if (!content || isSending) return

    // Add the question locally so it appears while the model is working.
    const nextMessages: ChatMessage[] = [...messages, { role: "user", content }]
    setMessages(nextMessages)
    setDraft("")
    setError("")
    setIsSending(true)

    try {
      // Send prior turns too, so the model can follow the conversation.
      const response = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages: nextMessages }),
      })
      // Read text first because proxy errors may be HTML instead of JSON.
      const responseText = await response.text()
      const contentType = response.headers.get("content-type") ?? ""
      let result: { reply?: unknown; detail?: unknown } = {}

      if (responseText && contentType.includes("json")) {
        try {
          const parsed: unknown = JSON.parse(responseText)
          if (typeof parsed === "object" && parsed !== null) {
            result = {
              reply: "reply" in parsed ? parsed.reply : undefined,
              detail: "detail" in parsed ? parsed.detail : undefined,
            }
          }
        } catch {
          if (response.ok) {
            throw new Error("The server returned an invalid response. Please try again.")
          }
        }
      }

      if (!response.ok) {
        const detail = typeof result.detail === "string" ? result.detail : ""
        throw new Error(detail || `Request failed (${response.status}).`)
      }
      if (typeof result.reply !== "string" || !result.reply.trim()) {
        throw new Error("The model returned an empty reply. Please try again.")
      }

      setMessages([...nextMessages, { role: "assistant", content: result.reply }])
    } catch (caughtError) {
      // Remove the unsent turn and put its text back so it can be retried.
      setMessages(messages)
      setDraft(content)
      setError(
        caughtError instanceof Error
          ? caughtError.message
          : "The request could not be completed.",
      )
    } finally {
      setIsSending(false)
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void sendMessage()
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault()
      void sendMessage()
    }
  }

  function startNewChat() {
    setMessages([])
    setDraft("")
    setError("")
  }

  return (
    <div className="chat-background flex min-h-screen flex-col text-foreground">
      <header className="mx-auto flex w-full max-w-5xl items-center justify-between px-5 py-5 sm:px-8 sm:py-7">
        <div className="flex items-center gap-3">
          <div className="flex size-10 items-center justify-center rounded-2xl bg-primary text-primary-foreground shadow-sm">
            <MessageCircle className="size-5" aria-hidden="true" />
          </div>
          <div>
            <h1 className="text-sm font-semibold tracking-tight sm:text-base">{healthInfo?.bot_name ?? "Shanks Bot"}</h1>
            <p className="text-xs text-muted-foreground">A chat with my locally hosted model</p>
          </div>
        </div>

        <div className="flex items-center gap-2 sm:gap-3">
          <div className="hidden items-center gap-2 rounded-full border border-border/70 bg-card/70 px-3 py-1.5 text-xs text-muted-foreground sm:flex">
            <span className="size-1.5 rounded-full bg-emerald-500" />
            {healthInfo?.model ?? (isHealthLoading ? "Loading model…" : "Model unavailable")} · local model
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={startNewChat}
            disabled={isSending}
            className="h-9 gap-2 rounded-xl bg-card/75 px-3"
          >
            <Plus className="size-4" aria-hidden="true" />
            <span className="hidden sm:inline">New chat</span>
            <span className="sm:hidden">New</span>
          </Button>
        </div>
      </header>

      <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col px-4 pb-5 sm:px-8 sm:pb-8">
        <div className="mb-5 px-1 sm:mb-6">
          <p className="mb-1 text-xs font-medium uppercase tracking-[0.18em] text-muted-foreground">Personal model playground</p>
          <h2 className="text-2xl font-semibold tracking-tight sm:text-3xl">Chat with my model</h2>
        </div>

        <section className="flex min-h-[64vh] flex-1 flex-col overflow-hidden rounded-[1.75rem] border border-border/70 bg-card/85 shadow-[0_20px_70px_-40px_rgba(15,23,42,0.25)] backdrop-blur-sm sm:min-h-[68vh]">
          <div
            aria-label="Conversation"
            aria-live="polite"
            className="flex-1 overflow-y-auto px-4 py-5 sm:px-8 sm:py-8"
          >
            {messages.length === 0 ? (
              <div className="mx-auto flex min-h-[42vh] max-w-2xl flex-col items-center justify-center text-center">
                <div className="mb-5 flex size-14 items-center justify-center rounded-2xl bg-primary/5 text-primary">
                  <Sparkles className="size-6" aria-hidden="true" />
                </div>
                <h3 className="text-lg font-semibold tracking-tight sm:text-xl">Start with a question</h3>
                <p className="mt-2 max-w-md text-sm leading-6 text-muted-foreground">
                  I&apos;m {healthInfo?.bot_name ?? "Shanks Bot"}, created by Shashank Ahire, a Cloud Platform Engineer. Ask me anything and try out the model running on my server. Your conversation stays in this tab.
                </p>
                <div className="mt-7 flex max-w-xl flex-wrap justify-center gap-2">
                  {suggestions.map((suggestion) => (
                    <button
                      key={suggestion}
                      type="button"
                      onClick={() => void sendMessage(suggestion)}
                      disabled={isSending}
                      className="rounded-full border border-border/80 bg-background/80 px-3.5 py-2 text-xs text-muted-foreground transition-colors hover:border-primary/30 hover:bg-primary/5 hover:text-foreground disabled:opacity-50 sm:text-sm"
                    >
                      {suggestion}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              <div className="mx-auto flex max-w-3xl flex-col gap-5">
                {messages.map((message, index) => (
                  <div
                    key={`${message.role}-${index}`}
                    className={`flex items-start gap-3 ${message.role === "user" ? "flex-row-reverse" : ""}`}
                  >
                    <div
                      className={`mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-xl ${
                        message.role === "user"
                          ? "bg-primary text-primary-foreground"
                          : "bg-primary/5 text-primary"
                      }`}
                    >
                      {message.role === "user" ? (
                        <User className="size-4" aria-hidden="true" />
                      ) : (
                        <Bot className="size-4" aria-hidden="true" />
                      )}
                    </div>
                    <div
                      className={`max-w-[85%] whitespace-pre-wrap break-words rounded-2xl px-4 py-3 text-sm leading-6 sm:max-w-[78%] ${
                        message.role === "user"
                          ? "rounded-tr-md bg-primary text-primary-foreground"
                          : "rounded-tl-md bg-muted/70 text-foreground"
                      }`}
                    >
                      {message.content}
                    </div>
                  </div>
                ))}

                {isSending && (
                  <div className="flex items-start gap-3" role="status" aria-label="The assistant is replying">
                    <div className="mt-0.5 flex size-8 items-center justify-center rounded-xl bg-primary/5 text-primary">
                      <Bot className="size-4" aria-hidden="true" />
                    </div>
                    <div className="flex items-center gap-2 rounded-2xl rounded-tl-md bg-muted/70 px-4 py-3 text-sm text-muted-foreground">
                      <LoaderCircle className="size-4 animate-spin" aria-hidden="true" />
                      Thinking…
                    </div>
                  </div>
                )}
                <div ref={bottomRef} />
              </div>
            )}
          </div>

          <div className="border-t border-border/70 bg-background/55 p-3 sm:p-5">
            {error && (
              <p role="alert" className="mx-auto mb-3 max-w-3xl rounded-xl border border-destructive/20 bg-destructive/5 px-4 py-2.5 text-sm text-destructive">
                {error}
              </p>
            )}
            <form onSubmit={handleSubmit} className="mx-auto max-w-3xl">
              <div className="flex items-end gap-2 rounded-2xl border border-border bg-card p-1.5 shadow-sm transition-shadow focus-within:border-primary/30 focus-within:ring-3 focus-within:ring-primary/5 sm:p-2">
                <Textarea
                  value={draft}
                  maxLength={2000}
                  onChange={(event) => setDraft(event.target.value)}
                  onKeyDown={handleKeyDown}
                  placeholder="Message Shanks Bot…"
                  aria-label="Your message"
                  rows={1}
                  disabled={isSending}
                  className="min-h-11 max-h-32 resize-none border-0 bg-transparent px-3 py-3 shadow-none focus-visible:border-transparent focus-visible:ring-0 dark:bg-transparent"
                />
                <Button
                  type="submit"
                  disabled={!draft.trim() || isSending}
                  aria-label="Send message"
                  className="mb-0.5 size-10 shrink-0 rounded-xl p-0"
                >
                  {isSending ? (
                    <LoaderCircle className="size-4 animate-spin" aria-hidden="true" />
                  ) : (
                    <Send className="size-4" aria-hidden="true" />
                  )}
                </Button>
              </div>
              <p className="mt-2 text-center text-[11px] text-muted-foreground sm:text-xs">
                Enter to send · Shift + Enter for a new line · Chat history is temporary
              </p>
            </form>
          </div>
        </section>
        <footer className="py-4 text-center text-xs text-muted-foreground">
          Created by{" "}
          <a
            href="https://www.linkedin.com/in/shashank-ahire-a5841b20b"
            target="_blank"
            rel="noopener noreferrer"
            className="font-medium text-foreground underline-offset-4 hover:underline"
          >
            Shashank Ahire
          </a>
          {" "}· Cloud Platform Engineer
        </footer>
      </main>
    </div>
  )
}

export default App
