// api/chat.js — Vercel Serverless Function
// 🔒 GROQ_API_KEY is stored as a Vercel Environment Variable (server-side only)
// It is NEVER sent to the browser or included in the frontend bundle.

export default async function handler(req, res) {
  // Only allow POST requests
  if (req.method !== 'POST') {
    return res.status(405).json({ error: 'Method not allowed' })
  }

  const { messages, model, temperature, max_tokens } = req.body || {}

  // Validate input & enforce safe bounds
  if (!messages || !Array.isArray(messages) || messages.length === 0 || messages.length > 30) {
    return res.status(400).json({ error: 'Invalid request: messages array (1-30 items) required' })
  }

  const ALLOWED_MODELS = new Set([
    'llama-3.3-70b-versatile',
    'llama-3.1-8b-instant',
    'mixtral-8x7b-32768',
  ])
  const safeModel = ALLOWED_MODELS.has(model) ? model : 'llama-3.3-70b-versatile'
  const safeMaxTokens = Math.min(Math.max(Number(max_tokens) || 400, 1), 800)
  const safeTemperature = Math.min(Math.max(Number(temperature ?? 0.7), 0), 1.5)
  const safeMessages = messages.map(m => ({
    role: ['system', 'user', 'assistant'].includes(m?.role) ? m.role : 'user',
    content: String(m?.content || '').slice(0, 4000),
  }))

  // Try server-side key first, then fall back to user-provided key from request header
  const serverKey = process.env.GROQ_API_KEY
  const userKey = req.headers['x-groq-key'] || ''
  const apiKey = (serverKey && serverKey.trim().length > 0) ? serverKey.trim() : userKey.trim()

  if (!apiKey) {
    return res.status(401).json({
      error: 'No API key available. Please set GROQ_API_KEY in Vercel environment variables.'
    })
  }

  try {
    const groqResponse = await fetch('https://api.groq.com/openai/v1/chat/completions', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': `Bearer ${apiKey}`
      },
      body: JSON.stringify({
        model: safeModel,
        messages: safeMessages,
        temperature: safeTemperature,
        max_tokens: safeMaxTokens
      })
    })

    const data = await groqResponse.json()

    if (!groqResponse.ok) {
      return res.status(groqResponse.status).json({
        error: data?.error?.message || `Groq API error: HTTP ${groqResponse.status}`
      })
    }

    return res.status(200).json(data)
  } catch (err) {
    console.error('[api/chat] Groq fetch error:', err)
    return res.status(500).json({ error: 'Network error connecting to Groq API' })
  }
}
