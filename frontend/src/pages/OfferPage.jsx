import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { ErrorMessage } from "../components/Feedback";
import { apiRequest } from "../services/api";

const rupees = value => `₹${Number(value).toLocaleString("en-IN")}`;
const day = value => value ? new Date(value).toLocaleDateString(undefined, { dateStyle: "long" }) : "";

// The candidate's one-time link from the offer email. Opening it changes nothing; the answer is sent only from the form.
// The token goes in request bodies, never in API URLs, so it stays out of server access logs.
export default function OfferPage() {
  const [params] = useSearchParams();
  const token = params.get("token") || "";
  const [offer, setOffer] = useState(null);
  const [linkError, setLinkError] = useState(token ? "" : "This link is missing its code. Open the link from your email again.");
  const [choice, setChoice] = useState("");
  const [signedName, setSignedName] = useState("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!token) return undefined;
    let live = true;
    apiRequest("/public/offers/view", { method: "POST", body: { token } })
      .then(result => { if (live) setOffer(result); })
      .catch(err => { if (live) setLinkError(err.message); });
    return () => { live = false; };
  }, [token]);

  async function download() {
    try {
      const blob = await apiRequest("/public/offers/letter", { method: "POST", body: { token }, responseType: "blob" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `offer-${offer.code}.pdf`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      setError(err.message);
    }
  }

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const body = { token, decision: choice, ...(choice === "accept" ? { signed_name: signedName } : { reason: reason || null }) };
      setOffer(await apiRequest("/public/offers/respond", { method: "POST", body }));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  const salary = offer?.salary;
  return (
    <div className="public-page">
      <main className="public-layout offer-layout">
        <section className="panel offer-letter">
          {linkError ? <ErrorMessage>{linkError}</ErrorMessage> : !offer ? (
            <div className="loading-row" role="status"><span className="spinner" />Opening your offer…</div>
          ) : (
            <>
              <div className="eyebrow">{offer.company_name} · OFFER OF EMPLOYMENT</div>
              <h1>{offer.position_title}</h1>
              <p>Dear {offer.candidate_name}, we are pleased to offer you this position on the terms below.</p>
              <dl className="offer-terms">
                {offer.department && <><dt>Department</dt><dd>{offer.department}</dd></>}
                {offer.location && <><dt>Location</dt><dd>{offer.location}</dd></>}
                {offer.employment_type && <><dt>Employment type</dt><dd>{offer.employment_type}</dd></>}
                <dt>Joining date</dt><dd>{day(offer.joining_date)}</dd>
                <dt>Annual cost to company</dt><dd>{rupees(offer.annual_ctc)}</dd>
              </dl>
              {salary && <div className="offer-salary"><b>Monthly breakdown</b><dl><dt>Basic</dt><dd>{rupees(salary.basic)}</dd><dt>House rent allowance</dt><dd>{rupees(salary.hra)}</dd><dt>Special allowance</dt><dd>{rupees(salary.special_allowance)}</dd><dt>Gross salary</dt><dd>{rupees(salary.gross)}</dd>{salary.employer_pf > 0 && <><dt>Employer provident fund</dt><dd>{rupees(salary.employer_pf)}</dd></>}{salary.employer_esi > 0 && <><dt>Employer ESI</dt><dd>{rupees(salary.employer_esi)}</dd></>}</dl></div>}
              {offer.notes && <div className="offer-notes"><b>Other terms</b><p>{offer.notes}</p></div>}
              <button type="button" className="button button-quiet" onClick={download}>Download the offer letter (PDF)</button>
              <ErrorMessage>{error}</ErrorMessage>
              {offer.status === "accepted" && <div className="alert alert-success" role="status">You accepted this offer{offer.response?.signed_name ? ` as ${offer.response.signed_name}` : ""}. The team will contact you about your first day.</div>}
              {offer.status === "declined" && <div className="alert alert-info" role="status">You declined this offer. Thank you for letting us know.</div>}
              {offer.status === "expired" && <div className="alert alert-info" role="status">This offer has expired. Please contact the company if you are still interested.</div>}
              {offer.status === "sent" && (
                <form className="stack-form offer-response" onSubmit={submit}>
                  <p className="muted">Please answer by {day(offer.expires_at)}.</p>
                  <div className="offer-choice" role="radiogroup" aria-label="Your answer">
                    <label><input type="radio" name="decision" value="accept" checked={choice === "accept"} onChange={() => setChoice("accept")} />I accept this offer</label>
                    <label><input type="radio" name="decision" value="decline" checked={choice === "decline"} onChange={() => setChoice("decline")} />I decline this offer</label>
                  </div>
                  {choice === "accept" && <label>Type your full name to sign<input required minLength="2" maxLength="120" value={signedName} onChange={e => setSignedName(e.target.value)} placeholder={offer.candidate_name || ""} /></label>}
                  {choice === "decline" && <label>Reason (optional)<textarea rows="3" maxLength="1000" value={reason} onChange={e => setReason(e.target.value)} /></label>}
                  <button className="button button-primary" disabled={!choice || busy}>{busy ? "Sending…" : choice === "decline" ? "Decline the offer" : "Accept the offer"}</button>
                </form>
              )}
            </>
          )}
        </section>
      </main>
    </div>
  );
}
