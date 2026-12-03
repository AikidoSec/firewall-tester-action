import type { Response } from 'express'
import type { AppData, RequestWithAppData } from '../types.js'
import { getAppConfig } from '../zen/config.js'

const streams = new WeakMap<AppData, Set<Response>>()

function formatEvent(event: string, data: unknown) {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
}

export function realtimeStreamHandler(req: RequestWithAppData, res: Response) {
  const app = req.appData
  if (!app) {
    res.status(401).json({ message: 'Unauthorized' })
    return
  }

  let connections = streams.get(app)
  if (!connections) {
    connections = new Set()
    streams.set(app, connections)
  }

  res.set({
    'Content-Type': 'text/event-stream',
    'Cache-Control': 'no-cache'
  })
  const { serviceId, configUpdatedAt } = getAppConfig(app)
  res.write(formatEvent('config-updated', { serviceId, configUpdatedAt }))
  connections.add(res)
  const ping = setInterval(() => res.write(': ping\n\n'), 30_000)
  res.on('close', () => {
    clearInterval(ping)
    connections.delete(res)
  })
}

export function publishRealtimeEvent(
  app: AppData,
  event: string,
  data: unknown
) {
  const connections = streams.get(app)
  if (!connections?.size) {
    return false
  }

  const message = formatEvent(event, data)
  for (const stream of connections) {
    stream.write(message)
  }
  return true
}
