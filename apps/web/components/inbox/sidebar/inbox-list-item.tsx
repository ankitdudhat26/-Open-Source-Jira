/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { MouseEvent } from "react";
import { observer } from "mobx-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
// plane imports
import { Avatar } from "@makeplane/propel/components/avatar";
import { PriorityIcon } from "@plane/blocks/icons";
import { Tooltip } from "@makeplane/propel/components/tooltip";
import { Row } from "@plane/blocks/layout";
import { cn, getFileURL, renderFormattedDate } from "@plane/utils";
// components
// hooks
import { useLabel } from "@/hooks/store/use-label";
import { useMember } from "@/hooks/store/use-member";
import { useProjectInbox } from "@/hooks/store/use-project-inbox";
import { usePlatformOS } from "@/hooks/use-platform-os";
// local imports
import { InboxIssueStatus } from "../inbox-issue-status";

type InboxIssueListItemProps = {
  workspaceSlug: string;
  projectId: string;
  projectIdentifier?: string;
  inboxIssueId: string;
  setIsMobileSidebar: (value: boolean) => void;
};

// the full name, as on the request (first and last), else the display name
const fullNameOf = (user: { first_name?: string; last_name?: string; display_name?: string; email?: string }) =>
  `${user.first_name ?? ""} ${user.last_name ?? ""}`.trim() || user.display_name || user.email || "";

export const InboxIssueListItem = observer(function InboxIssueListItem(props: InboxIssueListItemProps) {
  const { workspaceSlug, projectId, inboxIssueId, projectIdentifier, setIsMobileSidebar } = props;
  // router
  const searchParams = useSearchParams();
  const selectedInboxIssueId = searchParams.get("inboxIssueId");
  // store
  const { currentTab, getIssueInboxByIssueId } = useProjectInbox();
  const { projectLabels } = useLabel();
  const { isMobile } = usePlatformOS();
  const { getUserDetails } = useMember();
  const inboxIssue = getIssueInboxByIssueId(inboxIssueId);
  const issue = inboxIssue?.issue;

  const handleIssueRedirection = (event: MouseEvent, currentIssueId: string | undefined) => {
    if (selectedInboxIssueId === currentIssueId) event.preventDefault();
    setIsMobileSidebar(false);
  };

  if (!issue) return <></>;

  const createdByDetails = issue?.created_by ? getUserDetails(issue?.created_by) : undefined;
  // a client who sent it through the Intake link is not in the member list: the request carries their name
  const sender = inboxIssue?.created_by_detail;
  const isIntakeBot = !!createdByDetails?.email?.includes("intake@plane.so");
  const creatorName = createdByDetails ? fullNameOf(createdByDetails) : sender ? fullNameOf(sender) : "";
  const creatorEmail = createdByDetails?.email || sender?.email;

  return (
    <>
      <Link
        id={`inbox-issue-list-item-${issue.id}`}
        key={`${projectId}_${issue.id}`}
        href={`/${workspaceSlug}/projects/${projectId}/intake?currentTab=${currentTab}&inboxIssueId=${issue.id}`}
        onClick={(e) => handleIssueRedirection(e, issue.id)}
      >
        <Row
          className={cn(
            `relative flex cursor-pointer flex-col gap-2 border border-t-transparent border-r-transparent border-b-subtle-1 border-l-transparent py-4 transition-all hover:bg-accent-primary/5`,
            { "border border-accent-strong": selectedInboxIssueId === issue.id }
          )}
        >
          <div className="space-y-1">
            <div className="relative flex items-center justify-between gap-2">
              <div className="flex-shrink-0 text-11 font-medium text-tertiary">
                {projectIdentifier}-{issue.sequence_id}
              </div>
              <div className="flex items-center gap-2">
                {inboxIssue.status !== -2 && <InboxIssueStatus inboxIssue={inboxIssue} iconSize={12} />}
              </div>
            </div>
            <h3 className="w-full truncate text-13">{issue.name}</h3>
          </div>

          <div className="flex items-center justify-between">
            <div className="flex flex-wrap items-center gap-2">
              <Tooltip label={`Created on: ${renderFormattedDate(issue.created_at ?? "") ?? ""}`} disabled={isMobile}>
                <div className="text-11 text-secondary">{renderFormattedDate(issue.created_at ?? "")}</div>
              </Tooltip>

              <div className="rounded-full border-2 border-strong-1" />

              {issue.priority && (
                <Tooltip label={`Priority: ${issue.priority ?? "None"}`}>
                  <PriorityIcon priority={issue.priority} />
                </Tooltip>
              )}

              {issue.label_ids && issue.label_ids.length > 3 ? (
                <div className="relative flex !h-[17.5px] items-center gap-1 rounded-sm border border-strong px-1 text-11">
                  <span className="bg-orange-400 h-2 w-2 rounded-full" />
                  <span className="max-w-28 truncate normal-case">{`${issue.label_ids.length} labels`}</span>
                </div>
              ) : (
                <>
                  {(issue.label_ids ?? []).map((labelId) => {
                    const labelDetails = projectLabels?.find((l) => l.id === labelId);
                    if (!labelDetails) return null;
                    return (
                      <div
                        key={labelId}
                        className="relative flex !h-[17.5px] items-center gap-1 rounded-sm border border-strong px-1 text-11"
                      >
                        <span
                          className="h-2 w-2 rounded-full"
                          style={{
                            backgroundColor: labelDetails.color,
                          }}
                        />
                        <span className="max-w-28 truncate normal-case">{labelDetails.name}</span>
                      </div>
                    );
                  })}
                </>
              )}
            </div>
            {/* created by: always the avatar and the name, whether the sender is a member (a client can be a guest of
                the workspace) or a client known only from the request */}
            {isIntakeBot ? (
              <Avatar alt="HLIS Flow" fallback="H" size="xs" />
            ) : creatorName ? (
              <Tooltip
                label={`Created by ${creatorName}${creatorEmail ? ` · ${creatorEmail}` : ""}`}
                disabled={isMobile}
              >
                <span className="flex max-w-32 shrink-0 items-center gap-1 text-11 text-tertiary">
                  <Avatar
                    alt={creatorName}
                    src={createdByDetails?.avatar_url ? getFileURL(createdByDetails.avatar_url) : undefined}
                    fallback={creatorName[0]?.toUpperCase() ?? "?"}
                    size="xs"
                  />
                  <span className="truncate">{creatorName}</span>
                </span>
              </Tooltip>
            ) : null}
          </div>
        </Row>
      </Link>
    </>
  );
});
