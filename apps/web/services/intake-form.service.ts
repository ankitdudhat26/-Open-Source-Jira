/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { API_BASE_URL } from "@plane/constants";
// services
import { APIService } from "@/services/api.service";

export type TIntakeFormFieldKey = "title" | "description" | "type" | "priority" | "labels" | "attachments";

export type TIntakeFormField = {
  key: TIntakeFormFieldKey;
  label: string;
  visible: boolean;
  /** always on the form (the title) */
  locked: boolean;
};

/** The request form of a project's Intake: its link (where invited clients log in) and its fields. */
export type TIntakeForm = {
  anchor: string;
  url: string;
  is_enabled: boolean;
  fields: TIntakeFormField[];
  /** members emailed when a client sends a request (nobody by default) */
  notify_member_ids: string[];
};

/** A client invited to the request form. */
export type TIntakeFormInvite = {
  id: string;
  email: string;
  name: string;
  /** they have an account and can log in */
  has_account: boolean;
  request_count: number;
  last_sent_at: string | null;
  created_at: string;
  /** every project the client can send requests to on the link — they pick one on the form when there are several */
  projects: TIntakeClientProject[];
  /** their other projects the viewer is not a member of — counted, not named */
  hidden_project_count: number;
};

/** One of an invited client's projects. */
export type TIntakeClientProject = {
  id: string;
  name: string;
  /** the project of this settings page */
  is_current: boolean;
  /** Intake and the request link are on — the client can pick it now */
  is_open: boolean;
  /** "invite": invited to its form; "member": a client of the project (managed in Members) */
  access: "invite" | "member";
  /** the admin may take it away here */
  can_remove: boolean;
};

/** A project the admin can add a client to (they administer it). */
export type TIntakeAddableProject = {
  id: string;
  name: string;
  identifier: string;
  intake_enabled: boolean;
  is_open: boolean;
};

/** A Microsoft Teams channel or chat that gets a card for every new Intake request. */
export type TIntakeTeamsChannel = {
  id: string;
  name: string;
  /** enough of the link to recognise it (the full link is a secret and never comes back) */
  url_masked: string;
  is_enabled: boolean;
  /** the last delivery: "sent", "failed" or "" before the first one */
  last_status: "" | "sent" | "failed";
  last_error: string;
  last_sent_at: string | null;
  failure_count: number;
  created_at: string;
};

const unwrap = <T>(promise: Promise<{ data: T }>): Promise<T> =>
  promise
    .then((response) => response?.data)
    .catch((error) => {
      throw error?.response?.data;
    });

/** The request form of each project's Intake: link, fields and the clients invited to it. */
export class IntakeFormService extends APIService {
  constructor() {
    super(API_BASE_URL);
  }

  private url(workspaceSlug: string, projectId: string) {
    return `/api/workspaces/${workspaceSlug}/projects/${projectId}/intake-form/`;
  }

  fetch(workspaceSlug: string, projectId: string): Promise<TIntakeForm> {
    return unwrap(this.get(this.url(workspaceSlug, projectId)));
  }

  update(
    workspaceSlug: string,
    projectId: string,
    data: {
      is_enabled?: boolean;
      fields?: Partial<Record<TIntakeFormFieldKey, { visible: boolean }>>;
      notify_member_ids?: string[];
    }
  ): Promise<TIntakeForm> {
    return unwrap(this.patch(this.url(workspaceSlug, projectId), data));
  }

  resetLink(workspaceSlug: string, projectId: string): Promise<TIntakeForm> {
    return unwrap(this.post(`${this.url(workspaceSlug, projectId)}reset-link/`));
  }

  fetchInvites(workspaceSlug: string, projectId: string): Promise<TIntakeFormInvite[]> {
    return unwrap(this.get(`${this.url(workspaceSlug, projectId)}invites/`));
  }

  /** Invites the emails (again, for those already invited) — each is emailed the form's link unless `sendEmail` is off. */
  invite(workspaceSlug: string, projectId: string, emails: string[], sendEmail = true): Promise<TIntakeFormInvite[]> {
    return unwrap(this.post(`${this.url(workspaceSlug, projectId)}invites/`, { emails, send_email: sendEmail }));
  }

  removeInvite(workspaceSlug: string, projectId: string, inviteId: string): Promise<void> {
    return unwrap(this.delete(`${this.url(workspaceSlug, projectId)}invites/${inviteId}/`));
  }

  /** The projects the admin can add a client to (the ones they administer). */
  fetchClientProjects(workspaceSlug: string, projectId: string): Promise<TIntakeAddableProject[]> {
    return unwrap(this.get(`${this.url(workspaceSlug, projectId)}client-projects/`));
  }

  /** Lets an invited client send requests to another project on the same link (its request link is turned on). */
  addClientProject(
    workspaceSlug: string,
    projectId: string,
    inviteId: string,
    targetProjectId: string,
    sendEmail = true
  ): Promise<{ invites: TIntakeFormInvite[]; link_turned_on: boolean }> {
    return unwrap(
      this.post(`${this.url(workspaceSlug, projectId)}invites/${inviteId}/projects/`, {
        project_id: targetProjectId,
        send_email: sendEmail,
      })
    );
  }

  removeClientProject(
    workspaceSlug: string,
    projectId: string,
    inviteId: string,
    targetProjectId: string
  ): Promise<{ invites: TIntakeFormInvite[] }> {
    return unwrap(this.delete(`${this.url(workspaceSlug, projectId)}invites/${inviteId}/projects/${targetProjectId}/`));
  }

  // ---- Microsoft Teams --------------------------------------------------------------------------------------------

  private teamsUrl(workspaceSlug: string, projectId: string) {
    return `/api/workspaces/${workspaceSlug}/projects/${projectId}/intake-teams/`;
  }

  fetchTeamsChannels(workspaceSlug: string, projectId: string): Promise<TIntakeTeamsChannel[]> {
    return unwrap(this.get(this.teamsUrl(workspaceSlug, projectId)));
  }

  addTeamsChannel(
    workspaceSlug: string,
    projectId: string,
    data: { name: string; url: string }
  ): Promise<TIntakeTeamsChannel> {
    return unwrap(this.post(this.teamsUrl(workspaceSlug, projectId), data));
  }

  updateTeamsChannel(
    workspaceSlug: string,
    projectId: string,
    channelId: string,
    data: Partial<{ name: string; url: string; is_enabled: boolean }>
  ): Promise<TIntakeTeamsChannel> {
    return unwrap(this.patch(`${this.teamsUrl(workspaceSlug, projectId)}${channelId}/`, data));
  }

  removeTeamsChannel(workspaceSlug: string, projectId: string, channelId: string): Promise<void> {
    return unwrap(this.delete(`${this.teamsUrl(workspaceSlug, projectId)}${channelId}/`));
  }

  /** sends a sample card now; resolves with the channel and its new delivery status, or rejects with Teams' answer */
  testTeamsChannel(
    workspaceSlug: string,
    projectId: string,
    channelId: string
  ): Promise<{ ok: boolean; channel: TIntakeTeamsChannel }> {
    return unwrap(this.post(`${this.teamsUrl(workspaceSlug, projectId)}${channelId}/test/`));
  }
}

export const intakeFormService = new IntakeFormService();
