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
  const manager = canEdit(myRole);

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

  async function act(action: () => Promise<unknown>) {
    setProblem(null);
    try {
      await action();
      const value = await load();
      setMembers(value.members);
      setInvites(value.invites);
    } catch (error) {
      setProblem((error as Error).message);
    }
  }

  async function sendInvite(event: FormEvent) {
    event.preventDefault();
    if (!email.trim()) return;
    await act(() => api(`/api/projects/${projectId}/invites`, jsonInit("POST", { email: email.trim(), role })));
    setEmail("");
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
                    onChange={(event) =>
                      void act(() => api(`/api/projects/${projectId}/members/${member.user_id}`, jsonInit("PATCH", { role: event.target.value })))
                    }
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
                    onClick={() => {
                      if (window.confirm(`Remove ${member.email ?? "this person"} from the project?`))
                        void act(() => api(`/api/projects/${projectId}/members/${member.user_id}`, { method: "DELETE" }));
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
                    <button className="btn-small" onClick={() => void act(() => api(`/api/projects/${projectId}/invites/${invite.id}`, { method: "DELETE" }))}>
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
            <button type="submit" className="btn-primary" disabled={!email.trim()}>
              Send invitation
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
