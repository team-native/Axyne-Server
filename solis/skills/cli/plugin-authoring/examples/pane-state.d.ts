export type ToolCall = { id: string; tool: string; isDone: boolean }

declare module 'solis-code' {
  interface PluginState {
    'tool-calls': { calls: ToolCall[] }
  }
}
