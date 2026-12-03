import type { Response } from 'express'
import type { AppData, RequestWithAppData } from '../types.js'

const streams = new WeakMap<AppData, Set<Response>>()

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
  res.flushHeaders()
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

  const message = `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
  for (const stream of connections) {
    stream.write(message)
  }
  return true
}
