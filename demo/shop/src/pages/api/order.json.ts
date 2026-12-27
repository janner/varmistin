// Synthetic order-status endpoint. There is no order without a valid payload, so the
// intended answer is 400 with an error object, never 200 with a body a client cannot parse.
export const GET = () =>
  new Response(JSON.stringify({ error: 'invalid order payload' }), {
    status: 400,
    headers: { 'content-type': 'application/json' },
  });
