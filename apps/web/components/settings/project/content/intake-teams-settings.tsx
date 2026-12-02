/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import useSWR from "swr";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { Input, InputGroup } from "@makeplane/propel/components/input";
import { Switch } from "@makeplane/propel/components/switch";
import { ConfirmDialog } from "@plane/blocks/dialog";
import { setToast } from "@plane/blocks/toast";
import { calculateTimeAgo, cn } from "@plane/utils";
// services
import type { TIntakeTeamsChannel } from "@/services/intake-form.service";
import { intakeFormService } from "@/services/intake-form.service";

type Props = {
  workspaceSlug: string;
  projectId: string;
  /** Intake is on for the project */
  isIntakeEnabled: boolean;
};

type TApiError = { error?: string; channel?: TIntakeTeamsChannel } | undefined;

const errorText = (error: unknown, fallback: string) => (error as TApiError)?.error ?? fallback;

// Microsoft's steps (Teams "Workflows" app, checked November 2026)
const STEPS = [
  "In Microsoft Teams, select Apps in the left bar, search for “Workflows” and open it.",
  "Open the Create tab and search for “webhook”.",
  "For a channel choose “Send webhook alerts to a channel”; for a group chat choose “Send webhook alerts to a chat”.",
  "Give it a name, select Next, pick the team and channel (or the group chat), then Save.",
  "Copy the webhook link shown on the workflow's details page and paste it below.",
];

const NOTES = [
  "Shortcut for a channel: point at the channel name in the left list → ⋯ → Workflows. The ⋯ at the top of an open chat does not have it.",
  "To get the cards personally: in Workflows, open the workflow → Edit → step “Post card in a chat or channel” → set Post in to “Chat with Flow bot” and Recipient to your email → Save. They arrive in your “Workflows” chat; the link stays the same. One such workflow per person.",
  "A one-to-one chat between two people can't receive cards. Use a channel, or start a group chat (give it a name and send one message so it shows in the list).",
  "Workflows missing in Apps? Your Teams admin has to allow the Workflows app: Teams admin center → Teams apps → Manage apps → Workflows → Allowed.",
  "Use a standard channel (private channels may not receive cards). Cards appear as sent by “Workflows”. If the workflow is deleted in Teams, add it again and use Change link here.",
];

function DeliveryStatus({ channel }: { channel: TIntakeTeamsChannel }) {
  if (!channel.last_status) return <span className="text-caption-md-regular text-tertiary">No request posted yet</span>;
  const when = channel.last_sent_at ? calculateTimeAgo(channel.last_sent_at) : "";
  if (channel.last_status === "sent")
    // accepted by the Workflows service; the workflow then posts it (its run history in Teams shows any failure)
    return (
      <span className="flex flex-col gap-0.5">
        <span className="flex items-center gap-1.5 text-caption-md-regular text-success-primary">
          <span className="size-1.5 rounded-full bg-success-primary" />
          Teams accepted the last card {when}
        </span>
        <span className="text-caption-sm-regular text-tertiary">
          Not showing in Teams? Open Apps → Workflows → this workflow → Run history: the failed step says why.
        </span>
      </span>
    );
  return (
    <span className="flex items-start gap-1.5 text-caption-md-regular text-danger-primary">
      <span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-danger-primary" />
      <span>
        Last card failed {when}
        {channel.last_error ? `: ${channel.last_error}` : "."}
      </span>
    </span>
  );
}

/**
 * Settings → Intake → Microsoft Teams: every new Intake request of the project is posted to these Teams channels and
 * chats, with its title, who sent it and a link to open it. Each one is a Teams “Workflows” webhook link.
 */
export function IntakeTeamsSettings(props: Props) {
  const { workspaceSlug, projectId, isIntakeEnabled } = props;
  const [name, setName] = useState("");
  const [link, setLink] = useState("");
  const [isAdding, setIsAdding] = useState(false);
  const [isGuideOpen, setIsGuideOpen] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [newLink, setNewLink] = useState("");
  const [toRemove, setToRemove] = useState<TIntakeTeamsChannel | null>(null);

  const key = workspaceSlug && projectId ? ["INTAKE_TEAMS_CHANNELS", workspaceSlug, projectId] : null;
  const { data: channels, mutate } = useSWR(key, () => intakeFormService.fetchTeamsChannels(workspaceSlug, projectId), {
    revalidateOnFocus: false,
  });

  const replace = (channel: TIntakeTeamsChannel) =>
    mutate((current) => (current ?? []).map((item) => (item.id === channel.id ? channel : item)), {
      revalidate: false,
    });

  const sendTest = async (channel: TIntakeTeamsChannel, quiet = false) => {
    setBusyId(channel.id);
    try {
      const result = await intakeFormService.testTeamsChannel(workspaceSlug, projectId, channel.id);
      await replace(result.channel);
      setToast({
        type: "success",
        title: "Test card sent",
        message: `Check ${channel.name} in Teams — the card should be there in a few seconds.`,
      });
    } catch (error) {
      const failed = (error as TApiError)?.channel;
      if (failed) await replace(failed);
      if (!quiet || failed)
        setToast({
          type: "error",
          title: "Teams did not take the test card",
          message: errorText(error, "Check the link and try again."),
        });
    } finally {
      setBusyId(null);
    }
  };

  const handleAdd = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!name.trim() || !link.trim()) return;
    setIsAdding(true);
    try {
      const channel = await intakeFormService.addTeamsChannel(workspaceSlug, projectId, { name, url: link });
      await mutate((current) => [...(current ?? []), channel], { revalidate: false });
      setName("");
      setLink("");
      // a first card right away, so the admin sees in Teams that it works
      await sendTest(channel, true);
    } catch (error) {
      setToast({ type: "error", title: "Could not add the channel", message: errorText(error, "Try again.") });
    } finally {
      setIsAdding(false);
    }
  };

  const update = async (channel: TIntakeTeamsChannel, data: Partial<{ is_enabled: boolean; url: string }>) => {
    setBusyId(channel.id);
    try {
      await replace(await intakeFormService.updateTeamsChannel(workspaceSlug, projectId, channel.id, data));
      if (data.url !== undefined) {
        setEditingId(null);
        setNewLink("");
        setToast({ type: "success", title: "Link changed", message: "New requests go to the new link." });
      }
    } catch (error) {
      setToast({ type: "error", title: "Could not save", message: errorText(error, "Try again.") });
    } finally {
      setBusyId(null);
    }
  };

  const disabled = !isIntakeEnabled;

  return (
    <div className="flex flex-col gap-3">
      <div>
        <h4 className="text-h6-medium text-primary">Microsoft Teams</h4>
        <p className="mt-1 text-body-xs-regular text-tertiary">
          Post every new Intake request to a Teams channel or chat — its title, project, who sent it, priority and a
          link to open it here. Requests from the client link, from inside the app and from the API are all posted.
        </p>
      </div>

      {(channels ?? []).length > 0 && (
        <ul className="divide-y divide-subtle rounded-lg border border-subtle">
          {(channels ?? []).map((channel) => (
            <li key={channel.id} className="flex flex-col gap-2 px-4 py-3">
              <div className="flex flex-wrap items-center gap-3">
                <div className="min-w-0 flex-1">
                  <p className="truncate text-body-xs-medium text-primary">{channel.name}</p>
                  <p
                    className="truncate text-caption-md-regular text-tertiary"
                    title="Only the start of the link is shown"
                  >
                    {channel.url_masked}
                  </p>
                </div>
                <Button
                  variant="secondary"
                  size="sm"
                  stretch="auto"
                  label={busyId === channel.id ? "Sending..." : "Send test"}
                  disabled={disabled || busyId === channel.id || !channel.is_enabled}
                  onClick={() => void sendTest(channel)}
                />
                <Button
                  variant="ghost"
                  size="sm"
                  stretch="auto"
                  label="Change link"
                  disabled={disabled}
                  onClick={() => {
                    setEditingId(editingId === channel.id ? null : channel.id);
                    setNewLink("");
                  }}
                />
                <Button
                  variant="ghost"
                  size="sm"
                  stretch="auto"
                  label="Remove"
                  disabled={disabled}
                  onClick={() => setToRemove(channel)}
                />
                <Switch
                  size="sm"
                  checked={channel.is_enabled}
                  disabled={disabled || busyId === channel.id}
                  aria-label={`Post new requests to ${channel.name}`}
                  onCheckedChange={(checked) => void update(channel, { is_enabled: checked })}
                />
              </div>
              {!channel.is_enabled ? (
                <span className="text-caption-md-regular text-tertiary">Off — new requests are not posted here.</span>
              ) : (
                <DeliveryStatus channel={channel} />
              )}
              {editingId === channel.id && (
                <form
                  className="flex flex-col gap-2 sm:flex-row"
                  onSubmit={(event) => {
                    event.preventDefault();
                    if (newLink.trim()) void update(channel, { url: newLink });
                  }}
                >
                  <div className="min-w-0 flex-1">
                    <InputGroup size="md">
                      <Input
                        size="md"
                        id={`teams-link-${channel.id}`}
                        value={newLink}
                        onChange={(event) => setNewLink(event.target.value)}
                        placeholder="Paste the new Teams workflow link"
                        aria-label={`New Teams workflow link for ${channel.name}`}
                      />
                    </InputGroup>
                  </div>
                  <Button
                    type="submit"
                    variant="primary"
                    size="md"
                    stretch="auto"
                    label="Save link"
                    disabled={!newLink.trim() || busyId === channel.id}
                  />
                </form>
              )}
            </li>
          ))}
        </ul>
      )}

      <form
        onSubmit={(event) => void handleAdd(event)}
        className="flex flex-col gap-2 rounded-lg border border-subtle p-4"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="text-body-xs-medium text-primary">Add a Teams channel or chat</span>
          <button
            type="button"
            className="text-caption-md-medium text-accent-primary hover:underline"
            aria-expanded={isGuideOpen}
            onClick={() => setIsGuideOpen((open) => !open)}
          >
            {isGuideOpen ? "Hide how to get the link" : "How to get the link"}
          </button>
        </div>
        {isGuideOpen && (
          <ol className="flex list-decimal flex-col gap-1 pl-5 text-caption-md-regular text-secondary">
            {STEPS.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
        )}
        {isGuideOpen && (
          <ul className="flex list-disc flex-col gap-1 pl-5 text-caption-md-regular text-tertiary">
            {NOTES.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        )}
        <div className="grid gap-2 sm:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
          <InputGroup size="md">
            <Input
              size="md"
              id="teams-channel-name"
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="Name, e.g. Support team"
              aria-label="Channel name"
              maxLength={255}
              disabled={disabled}
            />
          </InputGroup>
          <InputGroup size="md">
            <Input
              size="md"
              id="teams-channel-link"
              value={link}
              onChange={(event) => setLink(event.target.value)}
              placeholder="Teams workflow link (https://…logic.azure.com/… or …powerplatform.com/…)"
              aria-label="Teams workflow link"
              disabled={disabled}
            />
          </InputGroup>
        </div>
        <div className={cn("flex items-center justify-between gap-2", { "opacity-60": disabled })}>
          <span className="text-caption-md-regular text-tertiary">
            {disabled ? "Turn on Intake for this project first." : "A test card is sent when you add it."}
          </span>
          <Button
            type="submit"
            variant="primary"
            size="md"
            stretch="auto"
            label={isAdding ? "Adding..." : "Add channel"}
            disabled={disabled || isAdding || !name.trim() || !link.trim()}
          />
        </div>
      </form>

      <ConfirmDialog
        isOpen={!!toRemove}
        handleClose={() => setToRemove(null)}
        handleSubmit={async () => {
          const channel = toRemove;
          setToRemove(null);
          if (!channel) return;
          try {
            await intakeFormService.removeTeamsChannel(workspaceSlug, projectId, channel.id);
            await mutate((current) => (current ?? []).filter((item) => item.id !== channel.id), { revalidate: false });
          } catch (error) {
            setToast({ type: "error", title: "Could not remove", message: errorText(error, "Try again.") });
          }
        }}
        title={`Remove ${toRemove?.name ?? ""}?`}
        content="New Intake requests stop going to this Teams channel. The workflow itself stays in Teams; delete it there if you no longer need it."
        isSubmitting={false}
        primaryButtonText={{ default: "Remove" }}
      />
    </div>
  );
}
