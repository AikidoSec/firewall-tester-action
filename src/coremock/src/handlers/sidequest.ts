import type { Express } from 'express'
import { checkToken } from '../middleware/checkToken.js'
import type { AppData, RequestWithAppData } from '../types.js'
import { publishRealtimeEvent } from './realtimeStream.js'

type SidequestFixture = {
  config: {
    enabled: boolean
    sidequestIPs: string[]
    updatedAt: number
  }
  decoyRequests: string[]
}

const fixtures = new WeakMap<AppData, SidequestFixture>()

export function registerSidequest(app: Express) {
  app.post(
    '/api/runtime/sidequest/fixture',
    checkToken,
    (req: RequestWithAppData, res) => {
      fixtures.set(req.appData!, {
        config: { ...req.body.config, updatedAt: Date.now() },
        decoyRequests: []
      })
      res.status(204).end()
    }
  )

  app.get(
    '/api/runtime/sidequest/fixture',
    checkToken,
    (req: RequestWithAppData, res) => {
      const state = fixtures.get(req.appData!)
      if (!state) {
        res.status(404).end()
        return
      }
      res.json(state)
    }
  )

  app.patch(
    '/api/runtime/sidequest/fixture',
    checkToken,
    (req: RequestWithAppData, res) => {
      const state = fixtures.get(req.appData!)
      if (!state) {
        res.status(404).end()
        return
      }
      state.config = req.body
      res.status(204).end()
    }
  )

  app.post(
    '/api/runtime/sidequest/fixture/ips-changed',
    checkToken,
    (req: RequestWithAppData, res) => {
      const app = req.appData!
      if (
        !fixtures.has(app) ||
        !publishRealtimeEvent(app, 'sidequest-ips-changed', req.body)
      ) {
        res.status(409).end()
        return
      }
      res.status(204).end()
    }
  )

  app.get(
    '/api/runtime/sidequest/config',
    checkToken,
    (req: RequestWithAppData, res) => {
      const state = fixtures.get(req.appData!)
      if (!state) {
        res.status(204).end()
        return
      }
      res.json(state.config)
    }
  )

  app.post(
    ['/api/runtime/sidequest/response', '/api/runtime/sidequest/submit'],
    checkToken,
    (req: RequestWithAppData, res) => {
      fixtures.get(req.appData!)?.decoyRequests.push(req.path)
      res.status(204).end()
    }
  )
}
