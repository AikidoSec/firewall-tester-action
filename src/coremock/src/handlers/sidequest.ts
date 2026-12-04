import type { Express, Response } from 'express'
import { setTimeout as delay } from 'node:timers/promises'
import { checkToken } from '../middleware/checkToken.js'
import type { AppData, RequestWithAppData } from '../types.js'
import { publishRealtimeEvent } from './realtimeStream.js'

type FixtureResponse = { response: object | 'timeout'; delayMs?: number }

type SidequestFixture = {
  config: {
    enabled: boolean
    sidequestIPs: string[]
    responseTimeoutMs: number
    maxBodySizeBytes: number
    maxInflightRequests: number
  }
  lookupResponses: (FixtureResponse & { path: string; method: string })[]
  submitResponses: (FixtureResponse & {
    continuationId: string
    answer: string
    challenge: string
  })[]
}

const fixtures = new WeakMap<
  AppData,
  {
    fixture: SidequestFixture
    updatedAt: number
    lookups: unknown[]
    submissions: unknown[]
  }
>()

async function reply(res: Response, match: FixtureResponse | undefined) {
  if (!match) {
    res.status(204).end()
    return
  }
  if (match.response === 'timeout') {
    return
  }
  if (match.delayMs) {
    await delay(match.delayMs)
  }
  if (!res.destroyed) {
    res.json(match.response)
  }
}

export function registerSidequest(app: Express) {
  app.post(
    '/api/runtime/sidequest/fixture',
    checkToken,
    (req: RequestWithAppData, res) => {
      fixtures.set(req.appData!, {
        fixture: req.body,
        updatedAt: Date.now(),
        lookups: [],
        submissions: []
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
      res.json({
        lookups: state.lookups,
        submissions: state.submissions,
        config: { ...state.fixture.config, updatedAt: state.updatedAt }
      })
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
      const { updatedAt, ...config } = req.body
      state.fixture.config = config
      state.updatedAt = updatedAt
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
      res.json({ ...state.fixture.config, updatedAt: state.updatedAt })
    }
  )

  app.post(
    '/api/runtime/sidequest/response',
    checkToken,
    (req: RequestWithAppData, res) => {
      const state = fixtures.get(req.appData!)
      state?.lookups.push(req.body)
      const match = state?.fixture.lookupResponses.find(
        ({ path, method }) =>
          path === req.body.path && method === req.body.method
      )
      return reply(res, match)
    }
  )

  app.post(
    '/api/runtime/sidequest/submit',
    checkToken,
    (req: RequestWithAppData, res) => {
      const state = fixtures.get(req.appData!)
      state?.submissions.push(req.body)
      const match = state?.fixture.submitResponses.find(
        ({ continuationId, answer, challenge }) =>
          continuationId === req.body.continuationId &&
          answer === req.body.bodyFields?.answer &&
          challenge === req.body.bodyFields?.challenge
      )
      return reply(res, match)
    }
  )
}
