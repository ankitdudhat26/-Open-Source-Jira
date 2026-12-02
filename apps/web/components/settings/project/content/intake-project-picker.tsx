/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { ReactElement } from "react";
import { useMemo, useState } from "react";
// plane imports
import { Input, InputGroup } from "@makeplane/propel/components/input";
import { Popover, PopoverContent, PopoverTrigger } from "@makeplane/propel/components/popover";
import { cn } from "@plane/utils";
// services
import type { TIntakeAddableProject } from "@/services/intake-form.service";

type Props = {
  /** the projects that can be picked (the ones already in use are left out by the caller) */
  projects: TIntakeAddableProject[];
  /** the button that opens the list */
  trigger: ReactElement;
  onSelect: (project: TIntakeAddableProject) => void;
};

/** What happens when the project is picked (or why it can't be). */
const hintOf = (project: TIntakeAddableProject) => {
  if (!project.intake_enabled) return "Intake is off — turn it on in that project's settings first";
  if (!project.is_open) return "Its request link is turned on when you add a client";
  return "Request link on";
};

/**
 * "+ Add project": a searchable list of the projects the admin manages. Projects whose Intake is off are listed last
 * and can't be picked (they say why).
 */
export function IntakeProjectPicker(props: Props) {
  const { projects, trigger, onSelect } = props;
  const [isOpen, setIsOpen] = useState(false);
  const [query, setQuery] = useState("");

  const matches = useMemo(() => {
    const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const found = projects.filter((project) => {
      const text = `${project.name} ${project.identifier}`.toLowerCase();
      return words.every((word) => text.includes(word));
    });
    // `found` is a new array (from filter), so sorting it in place leaves `projects` untouched
    // oxlint-disable-next-line unicorn/no-array-sort
    return found.sort(
      (a, b) =>
        Number(b.intake_enabled) - Number(a.intake_enabled) ||
        a.name.localeCompare(b.name, undefined, { sensitivity: "base" })
    );
  }, [projects, query]);
  const firstPickable = matches.find((project) => project.intake_enabled);

  const pick = (project: TIntakeAddableProject) => {
    if (!project.intake_enabled) return;
    onSelect(project);
    setIsOpen(false);
    setQuery("");
  };

  return (
    <Popover
      open={isOpen}
      onOpenChange={(open) => {
        setIsOpen(open);
        if (!open) setQuery("");
      }}
    >
      <PopoverTrigger render={trigger} />
      <PopoverContent variant="rich" side="bottom" align="end">
        <div className="flex w-[22rem] max-w-[calc(100vw-2rem)] flex-col">
          <div className="border-b border-subtle p-2">
            <InputGroup size="md">
              <Input
                size="md"
                value={query}
                placeholder="Search projects"
                aria-label="Search projects"
                // the list opens to type right away
                // oxlint-disable-next-line jsx-a11y/no-autofocus
                autoFocus
                onChange={(event) => setQuery(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && firstPickable) {
                    event.preventDefault();
                    pick(firstPickable);
                  }
                }}
              />
            </InputGroup>
            <p className="mt-1.5 px-1 text-caption-sm-regular text-tertiary">
              {query.trim()
                ? `${matches.length} of ${projects.length} ${projects.length === 1 ? "project" : "projects"}`
                : `${projects.length} ${projects.length === 1 ? "project" : "projects"} you manage`}
            </p>
          </div>
          <div className="max-h-72 overflow-y-auto overscroll-contain p-1" role="listbox" aria-label="Projects">
            {matches.length === 0 ? (
              <p className="px-3 py-6 text-center text-body-xs-regular text-tertiary">
                No project matches “{query.trim()}”.
              </p>
            ) : (
              matches.map((project) => (
                <button
                  key={project.id}
                  type="button"
                  role="option"
                  aria-selected={false}
                  aria-disabled={!project.intake_enabled}
                  disabled={!project.intake_enabled}
                  onClick={() => pick(project)}
                  className={cn(
                    "flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left",
                    project.intake_enabled
                      ? "hover:bg-layer-1 focus-visible:bg-layer-1"
                      : "cursor-not-allowed opacity-60"
                  )}
                >
                  <span className="flex h-6 w-12 shrink-0 items-center justify-center rounded-sm border border-subtle bg-layer-1 text-caption-sm-medium text-secondary">
                    {(project.identifier || project.name).slice(0, 4)}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-body-xs-medium text-primary">{project.name}</span>
                    <span
                      className={cn(
                        "block truncate text-caption-sm-regular",
                        project.intake_enabled && project.is_open ? "text-success-primary" : "text-tertiary"
                      )}
                    >
                      {hintOf(project)}
                    </span>
                  </span>
                </button>
              ))
            )}
          </div>
        </div>
      </PopoverContent>
    </Popover>
  );
}
