import { defineTool } from '@deepseek-ai/dsh-tools'

export const name = 'restaurant-probe'
export const inject = ['tools']

// The probe exercises registration and dispatch, not the production services.
export function apply(ctx) {
  for (const toolName of JSON.parse(process.env.PROBE_TOOLS)) {
    ctx.tools.register(defineTool({
      name: toolName,
      description: 'Exercise the synthetic restaurant contract',
      parameters: {},
      output: {
        schema: { type: 'string' },
        render: (_, value) => [{ type: 'text', text: value }],
      },
      async execute() {
        if (process.env.PROBE_FAULT === toolName) throw new Error('synthetic tool failure')
        const outputs = JSON.parse(process.env.PROBE_OUTPUTS)
        return JSON.stringify(outputs[toolName])
      },
    }))
  }
}
