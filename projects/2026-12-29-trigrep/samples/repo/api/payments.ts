export async function fetchPayment(paymentId: string): Promise<Payment> {
  const res = await fetch(`/api/v2/payments/${paymentId}`);
  if (!res.ok) throw new Error("deadline exceeded");
  return res.json();
}

export async function refundPayment(paymentId: string): Promise<Refund> {
  // TODO: add retry with backoff
  const res = await fetch(`/api/v1/refunds/${paymentId}`, { method: "POST" });
  return res.json();
}
