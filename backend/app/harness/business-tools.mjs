import { defineTool } from '@deepseek-ai/dsh-tools'

export const name = 'dining-snapshot'
export const inject = ['tools']

const descriptions = {
  search_restaurants: '根据当前任务的城市和硬约束稳定抽取门店。先调用此工具。',
  analyze_reviews: '检索完成后分析本轮样本评论，生成偏好证据。',
  score_restaurants: '根据本轮证据计算个体区间、群体分和待核实列表。',
  verify_recommendation: '独立回查当前任务的商户与评论，复核分数、顺序和限制。',
}

export function apply(ctx) {
  for (const tool of JSON.parse(process.env.DINING_TOOLS)) {
    ctx.tools.register(defineTool({
      name: tool,
      description: descriptions[tool],
      parameters: {},
      output: {
        schema: { type: 'string' },
        render: (_, value) => [{ type: 'text', text: value }],
      },
      async execute() {
        const response = await fetch(process.env.DINING_URL + '/' + tool, {
          method: 'POST',
          headers: { Authorization: 'Bearer ' + process.env.DINING_TOKEN },
          redirect: 'error',
          signal: AbortSignal.timeout(20000),
        })
        if (!response.ok) throw new Error('business_tool_failed')
        return await response.text()
      },
    }))
  }
}
