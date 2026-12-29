"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { assignableRoles, canEdit, canTouch, type Invite, type Member, type Role } from "../../../../lib/dashboardApi";
import { jsonInit, useDashboardApi } from "../../../../lib/useDashboardApi";

// Members and pending invitations of one project (plan task 7.10). Buttons are hidden by role; the backend refuses anything
// the role does not allow, including an admin touching an owner and removing the last owner.
export default function TeamPanel({ projectId, myRole }: { projectId: string; myRole: Role }) {
  const api = useDashboardApi();
  const [members, setMembers] = useState<Member[] | null>(null);
  const [invites, setInvites] = useState<Invite[]>([]);
  const [problem, setProblem] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("staff");
  const [busy, setBusy] = useState(false);
  const [me, setMe] = useState<string | null>(null);
  const manager = canEdit(myRole);

  useEffect(() => {
    let cancelled = false;
    api<{ email: string | null }>("/api/me")
      .then((value) => !cancelled && setMe(value.email))
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [api]);

  const load = useCallback(async () => {
    const list = await api<{ members: Member[] }>(`/api/projects/${projectId}/members`);
    const open = manager ? await api<{ invites: Invite[] }>(`/api/projects/${projectId}/invites`) : { invites: [] };
    return { members: list.members, invites: open.invites };
  }, [api, projectId, manager]);

  useEffect(() => {
    let cancelled = false;
    load()
      .then((value) => {
        if (cancelled) return;
        setMembers(value.members);
        setInvites(value.invites);
      })
      .catch((error: Error) => !cancelled && setProblem(error.message));
    return () => {
      cancelled = true;
    };
  }, [load]);

  // `mine` marks a change to your own role or membership: what you may see changes with it, so the page is loaded again.
  async function act(action: () => Promise<unknown>, mine = false) {
    setProblem(null);
    try {
      await action();
      if (mine) {
        // A full load on purpose: pages left behind stay alive with the old role otherwise.
        // eslint-disable-next-line @next/next/no-location-assign-relative-destination
        window.location.assign("/dashboard");
        return true;
      }
      const value = await load();
      setMembers(value.members);
      setInvites(value.invites);
      return true;
    } catch (error) {
      setProblem((error as Error).message);
      return false;
    }
  }

  async function sendInvite(event: FormEvent) {
    event.preventDefault();
    if (!email.trim() || busy) return;
    setBusy(true);
    if (await act(() => api(`/api/projects/${projectId}/invites`, jsonInit("POST", { email: email.trim(), role })))) setEmail("");
    setBusy(false);
  }

  function changeRole(member: Member, next: Role) {
    const mine = me !== null && member.email === me;
    const who = member.email ?? "this person";
    const question = mine
      ? `Change your own role to ${next}? You may lose the right to change it back.`
      : next === "owner"
        ? `Make ${who} an owner? Owners have full control, including over you.`
        : member.role === "owner"
          ? `Take the owner role away from ${who}?`
          : null;
    if (question && !window.confirm(question)) return;
    void act(() => api(`/api/projects/${projectId}/members/${member.user_id}`, jsonInit("PATCH", { role: next })), mine);
  }

  if (!members) return problem ? <p role="alert">{problem}</p> : <p>Loading team…</p>;
  return (
    <>
      {problem && <p role="alert">{problem}</p>}
      <table>
        <thead>
          <tr>
            <th>Person</th>
            <th>Role</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {members.map((member) => (
            <tr key={member.user_id}>
              <td>{member.email ?? member.user_id}</td>
              <td>
                {canTouch(myRole, member.role) ? (
                  <select
                    value={member.role}
                    aria-label={`Role of ${member.email ?? member.user_id}`}
                    onChange={(event) => changeRole(member, event.target.value as Role)}
                  >
                    {Array.from(new Set([member.role, ...assignableRoles(myRole)])).map((value) => (
                      <option key={value} value={value}>
                        {value}
                      </option>
                    ))}
                  </select>
                ) : (
                  member.role
                )}
              </td>
              <td>
                {canTouch(myRole, member.role) && (
                  <button
                    className="btn-danger btn-small"
                    aria-label={`Remove ${member.email ?? member.user_id}`}
                    onClick={() => {
                      const mine = me !== null && member.email === me;
                      const question = mine
                        ? "Remove yourself? You will lose access to this project."
                        : `Remove ${member.email ?? "this person"} from the project?`;
                      if (window.confirm(question))
                        void act(() => api(`/api/projects/${projectId}/members/${member.user_id}`, { method: "DELETE" }), mine);
                    }}
                  >
                    Remove
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {manager && (
        <>
          <h3>Invitations</h3>
          {invites.length === 0 ? (
            <p className="empty">No open invitations.</p>
          ) : (
            <ul className="rows">
              {invites.map((invite) => (
                <li key={invite.id} className="row">
                  <span className="row-text">
                    {invite.email}
                    <small>
                      {invite.role} · until {new Date(invite.expires_at).toLocaleDateString()}
                    </small>
                  </span>
                  {canTouch(myRole, invite.role) && (
                    <button
                      className="btn-small"
                      aria-label={`Cancel the invitation for ${invite.email}`}
                      onClick={() => {
                        if (window.confirm(`Cancel the invitation for ${invite.email}?`))
                          void act(() => api(`/api/projects/${projectId}/invites/${invite.id}`, { method: "DELETE" }));
                      }}
                    >
                      Cancel
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
          <form onSubmit={sendInvite} className="inline-form">
            <input
              type="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              placeholder="person@example.com"
              maxLength={254}
              aria-label="Email to invite"
              required
            />
            <select value={role} onChange={(event) => setRole(event.target.value as Role)} aria-label="Role to give">
              {assignableRoles(myRole).map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
            </select>
            <button type="submit" className="btn-primary" disabled={busy || !email.trim()}>
              {busy ? "Sending…" : "Send invitation"}
            </button>
          </form>
          <p>
            <small>
              The person joins automatically when they sign in with that verified email address. Invitations last 14 days.
              No email is sent yet: tell them to sign up.
            </small>
          </p>
        </>
      )}
    </>
  );
}
