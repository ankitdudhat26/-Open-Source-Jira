/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
// types
import type { TIssue } from "@plane/types";
// components
import { Row } from "@plane/blocks/layout";
import { ButtonAvatars } from "@/components/dropdowns/member/avatar";
// hooks
import { useMember } from "@/hooks/store/use-member";

type Props = {
  issue: TIssue;
};

/** Who created the work item (read-only). */
export const SpreadsheetCreatedByColumn = observer(function SpreadsheetCreatedByColumn(props: Props) {
  const { issue } = props;
  const { getUserDetails } = useMember();
  const creator = issue.created_by ? getUserDetails(issue.created_by) : undefined;
  const name = creator ? `${creator.first_name ?? ""} ${creator.last_name ?? ""}`.trim() || creator.display_name : "";

  return (
    <Row className="flex h-11 w-full items-center gap-2 border-b-[0.5px] border-subtle text-11 group-[.selected-issue-row]:bg-accent-primary/5 hover:bg-layer-1 group-[.selected-issue-row]:hover:bg-accent-primary/10">
      {creator ? (
        <>
          <ButtonAvatars showTooltip={false} userIds={creator.id} />
          <span className="truncate">{name}</span>
        </>
      ) : (
        <span className="text-placeholder">—</span>
      )}
    </Row>
  );
});
