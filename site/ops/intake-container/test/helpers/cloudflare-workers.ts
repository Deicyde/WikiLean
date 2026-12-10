// The two classes @cloudflare/containers takes from `cloudflare:workers`, as plain
// classes holding what the runtime would hand them.
export class DurableObject<Env = unknown> {
  constructor(public ctx: DurableObjectState, public env: Env) {}
}
export class WorkerEntrypoint<Env = unknown, Props = unknown> {
  constructor(public ctx: ExecutionContext & { props: Props }, public env: Env) {}
}
