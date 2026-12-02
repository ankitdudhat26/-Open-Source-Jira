/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { Switch } from "@makeplane/propel/components/switch";
import { ConfirmDialog } from "@plane/blocks/dialog";
import { setToast } from "@plane/blocks/toast";
// services
import type { TIntakeAddableProject, TIntakeFormInvite } from "@/services/intake-form.service";
import { intakeFormService } from "@/services/intake-form.service";
// local imports
import { IntakeProjectPicker } from "./intake-project-picker";

type Props = {
  workspaceSlug: string;
  projectId: string;
  /** the clients invited on this page */
  invites: TIntakeFormInvite[] | undefined;
  /** the projects the admin can add clients to */
  addableProjects: TIntakeAddableProject[] | undefined;
  /** the list of projects could not be loaded */
  projectsError: boolean;
  /** "Send an invitation email with the link" is on: a client added to a project is told by email */
  sendEmail: boolean;
  /** the clients' new state, or nothing to reload it */
  onInvitesChange: (invites?: TIntakeFormInvite[]) => void;
  /** a project's request link may have been turned on */
  onProjectsChange: () => void;
};

/**
 * A client's access to a project: "on" (invited, removable here), "locked" (invited, but Roles & access does not let
 * this admin remove it), "member" (a client of the project — managed in its Members) or "off".
 */
type TAccess = "on" | "locked" | "member" | "off";

const errorMessage = (error: unknown, fallback: string) => (error as { error?: string } | undefined)?.error ?? fallback;

const accessOf = (invite: TIntakeFormInvite, projectId: string): TAccess => {
  const project = (invite.projects ?? []).find((item) => item.id === projectId);
  if (!project) return "off";
  if (project.access === "member") return "member";
  return project.can_remove ? "on" : "locked";
};

const CAPTION: Record<TAccess, string> = {
  on: "Can send requests here",
  locked: "Can send requests here — your role can't remove clients from this project",
  member: "Can send requests here — a client of this project, managed in its Members",
  off: "Cannot send requests here",
};

const plural = (count: number, word: string) => `${count} ${count === 1 ? word : `${word}s`}`;

/** A dashed note in place of the project list. */
const notice = (text: string, tone = "text-tertiary") => (
  <p className={`rounded-lg border border-dashed border-subtle px-4 py-3 text-body-xs-regular ${tone}`}>{text}</p>
);

/**
 * Settings → Intake → Client projects: the other projects the invited clients can send requests to through this same
 * link. Each project lists every invited client with a switch; with more than one project a client picks the project
 * on the request form, and the request lands in that project's Intake.
 */
export function IntakeClientProjectsSection(props: Props) {
  const { workspaceSlug, projectId, invites, addableProjects, projectsError, sendEmail } = props;
  const { onInvitesChange, onProjectsChange } = props;
  // projects added here that no client has yet (they stay listed until the page is left)
  const [addedIds, setAddedIds] = useState<string[]>([]);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [toRemove, setToRemove] = useState<TIntakeAddableProject | null>(null);

  const isLoading = invites === undefined || (addableProjects === undefined && !projectsError);
  const clients = invites ?? [];
  const manageable = (addableProjects ?? []).filter((project) => project.id !== projectId);
  const inUse = new Set(clients.flatMap((invite) => (invite.projects ?? []).map((project) => project.id)));
  const shown = manageable.filter((project) => inUse.has(project.id) || addedIds.includes(project.id));
  const options = manageable.filter((project) => !shown.some((item) => item.id === project.id));
  const emailNote = sendEmail
    ? "Clients you switch on are emailed the link — turn off “Send an invitation email” above to skip the email."
    : "No email is sent — “Send an invitation email” above is off.";

  const countOf = (project: TIntakeAddableProject, states: TAccess[]) =>
    clients.filter((invite) => states.includes(accessOf(invite, project.id))).length;

  const add = (invite: TIntakeFormInvite, project: TIntakeAddableProject) =>
    intakeFormService.addClientProject(workspaceSlug, projectId, invite.id, project.id, sendEmail);
  const remove = (invite: TIntakeFormInvite, project: TIntakeAddableProject) =>
    intakeFormService.removeClientProject(workspaceSlug, projectId, invite.id, project.id);

  const toggle = async (invite: TIntakeFormInvite, project: TIntakeAddableProject, on: boolean) => {
    setBusyKey(`${project.id}:${invite.id}`);
    try {
      if (on) {
        const result = await add(invite, project);
        onInvitesChange(result.invites);
        if (result.link_turned_on) onProjectsChange();
        setToast({
          type: "success",
          title: `${invite.email} added to ${project.name}`,
          message:
            `They can pick ${project.name} on the same link.` +
            (result.link_turned_on ? ` ${project.name}'s request link was turned on.` : "") +
            (sendEmail ? " They were emailed." : ""),
        });
      } else {
        const result = await remove(invite, project);
        onInvitesChange(result.invites);
        setToast({
          type: "success",
          title: `${invite.email} removed from ${project.name}`,
          message: `They can no longer send requests to ${project.name}. Requests already sent stay there.`,
        });
      }
    } catch (error) {
      setToast({ type: "error", title: "Error!", message: errorMessage(error, "The change could not be saved.") });
    } finally {
      setBusyKey(null);
    }
  };

  /** Adds every client who is off (or removes every removable one), then reloads the list once. */
  const setAll = async (project: TIntakeAddableProject, on: boolean) => {
    const targets = clients.filter((invite) => accessOf(invite, project.id) === (on ? "off" : "on"));
    if (!targets.length) return;
    const kept = countOf(project, ["member", "locked"]);
    setBusyKey(`${project.id}:*`);
    const results = await Promise.allSettled(
      targets.map((invite) => (on ? add(invite, project) : remove(invite, project)))
    );
    const done = results.filter((result) => result.status === "fulfilled").length;
    const linkTurnedOn = results.some(
      (result) => result.status === "fulfilled" && "link_turned_on" in result.value && result.value.link_turned_on
    );
    if (linkTurnedOn) onProjectsChange();
    // the list as it is now (the answers came back in any order); if that fails, a revalidation
    try {
      onInvitesChange(await intakeFormService.fetchInvites(workspaceSlug, projectId));
    } catch {
      onInvitesChange();
    }
    const failed = results.find((result): result is PromiseRejectedResult => result.status === "rejected");
    if (failed) {
      setToast({
        type: "error",
        title: "Error!",
        message: `${errorMessage(failed.reason, "Some changes could not be saved.")} ${done} of ${targets.length} were saved.`,
      });
    } else if (on) {
      setToast({
        type: "success",
        title: `All clients added to ${project.name}`,
        message:
          `${plural(done, "client")} can pick ${project.name} on the same link.` +
          (linkTurnedOn ? ` ${project.name}'s request link was turned on.` : "") +
          (sendEmail ? " They were emailed." : ""),
      });
    } else {
      setToast({
        type: "success",
        title: `Clients removed from ${project.name}`,
        message:
          `${plural(done, "client")} can no longer send requests to ${project.name}.` +
          (kept ? ` ${plural(kept, "client")} keep access (managed in its Members or beyond your role).` : ""),
      });
      setAddedIds((ids) => ids.filter((id) => id !== project.id));
    }
    setBusyKey(null);
  };

  let body: React.ReactNode;
  if (isLoading) {
    body = <p className="px-1 text-body-xs-regular text-tertiary">Loading projects…</p>;
  } else if (clients.length === 0) {
    body = notice("Invite clients above first — then add the projects they may send requests to.");
  } else if (projectsError && shown.length === 0) {
    body = notice("Your projects could not be loaded. Reload the page to try again.", "text-danger-primary");
  } else if (shown.length === 0) {
    body = notice(
      manageable.length === 0
        ? "Your invited clients can send requests to this project only. You don't manage any other project in this workspace, so there is nothing to add."
        : "Your invited clients can send requests to this project only. Use “+ Add project” to let them send requests to another project you manage, through the same link."
    );
  } else {
    body = shown.map((project) => {
      const states = clients.map((invite) => accessOf(invite, project.id));
      const onCount = states.filter((state) => state !== "off").length;
      const removable = states.filter((state) => state === "on").length;
      const canAdd = project.intake_enabled;
      const onlyHere = onCount === 0;
      let status = `${onCount} of ${plural(clients.length, "client")} can send requests here`;
      if (!canAdd) status += ` · Intake is off in ${project.name} — turn it on in its settings to add clients`;
      else if (!project.is_open)
        status += onCount > 0 ? " · its request link is off" : " · its request link turns on with the first client";
      return (
        <div key={project.id} className="rounded-lg border border-subtle">
          <div className="flex flex-wrap items-center gap-3 border-b border-subtle px-4 py-3">
            <div className="min-w-0 flex-1">
              <p className="truncate text-body-sm-medium text-primary">{project.name}</p>
              <p className="text-caption-md-regular text-tertiary">{status}</p>
            </div>
            <Button
              variant="ghost"
              size="sm"
              stretch="auto"
              label="Add all"
              disabled={busyKey !== null || !canAdd || states.every((state) => state !== "off")}
              onClick={() => void setAll(project, true)}
            />
            <span
              title={
                !onlyHere && removable === 0
                  ? "These clients keep access through the project's Members, or your role can't remove them"
                  : undefined
              }
            >
              <Button
                variant="ghost"
                size="sm"
                stretch="auto"
                label="Remove project"
                disabled={busyKey !== null || (!onlyHere && removable === 0)}
                onClick={() =>
                  onlyHere ? setAddedIds((ids) => ids.filter((id) => id !== project.id)) : setToRemove(project)
                }
              />
            </span>
          </div>
          <div className="divide-y divide-subtle">
            {clients.map((invite, index) => {
              const state = states[index];
              const fixed = state === "member" || state === "locked" || (state === "off" && !canAdd);
              return (
                <div key={invite.id} className="flex items-center gap-3 px-4 py-2.5">
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-body-xs-medium text-primary">
                      {invite.email}
                      {invite.name && <span className="font-normal text-tertiary"> · {invite.name}</span>}
                    </p>
                    <p className="text-caption-sm-regular text-tertiary">{CAPTION[state]}</p>
                  </div>
                  <Switch
                    size="sm"
                    checked={state !== "off"}
                    disabled={fixed || busyKey !== null}
                    aria-label={`${invite.email} can send requests to ${project.name}`}
                    onCheckedChange={(checked) => void toggle(invite, project, checked)}
                  />
                </div>
              );
            })}
          </div>
        </div>
      );
    });
  }

  const removeCount = toRemove ? countOf(toRemove, ["on"]) : 0;
  const keptCount = toRemove ? countOf(toRemove, ["member", "locked"]) : 0;

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-[44rem]">
          <h4 className="text-h6-medium text-primary">Client projects</h4>
          <p className="mt-1 text-body-xs-regular text-tertiary">
            Let the clients invited above send requests to your other projects through this same link. Add a project,
            then switch on the clients who may use it. A client with more than one project picks the project on the
            request form, and the request lands in that project&apos;s Intake. A client with one project sees no project
            choice. {emailNote}
          </p>
        </div>
        {addableProjects && (
          <span title={options.length === 0 ? "No other project you manage to add" : undefined}>
            <IntakeProjectPicker
              projects={options}
              onSelect={(project) => setAddedIds((ids) => [...ids, project.id])}
              trigger={
                <Button
                  variant="secondary"
                  size="md"
                  stretch="auto"
                  label="+ Add project"
                  disabled={busyKey !== null || options.length === 0 || clients.length === 0}
                />
              }
            />
          </span>
        )}
      </div>

      {body}

      <ConfirmDialog
        isOpen={!!toRemove}
        handleClose={() => setToRemove(null)}
        handleSubmit={async () => {
          const project = toRemove;
          setToRemove(null);
          if (project) await setAll(project, false);
        }}
        title={`Remove ${toRemove?.name ?? ""} for these clients?`}
        content={
          toRemove
            ? `${plural(removeCount, "client")} of this page can no longer send requests to ${toRemove.name} on this link.` +
              (keptCount
                ? ` ${plural(keptCount, "client")} keep access — managed in ${toRemove.name}'s Members, or beyond your role.`
                : "") +
              " Requests already sent stay in its Intake, and the project itself is not changed."
            : ""
        }
        isSubmitting={false}
        primaryButtonText={{ default: "Remove" }}
      />
    </div>
  );
}
