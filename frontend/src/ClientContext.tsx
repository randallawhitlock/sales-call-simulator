import { createContext, useContext } from 'react'
import { createClient, type AppClient } from './client.ts'

/** The default is the real HTTP client, so only a test that wants a fake provides one. */
export const ClientContext = createContext<AppClient>(createClient())

export function useAppClient(): AppClient {
  return useContext(ClientContext)
}
