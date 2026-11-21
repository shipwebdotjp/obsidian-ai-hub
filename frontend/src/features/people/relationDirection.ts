import { PersonRelationSummary } from "./types";

export interface RelationDirection {
  other: { person_id: string; display_name: string };
  label: string;
  directed: boolean;
  outgoing: boolean;
}

/**
 * Resolve a relation from the perspective of ``centerPersonId``.
 *
 * ``label`` uses the forward label when the center is the subject and the
 * reverse label when the center is the object. ``outgoing`` says whether the
 * directed edge points away from the center.
 */
export function getRelationDirection(
  centerPersonId: string,
  relation: PersonRelationSummary,
): RelationDirection {
  const isSubject = relation.subject.person_id === centerPersonId;
  return {
    other: isSubject ? relation.object : relation.subject,
    label: isSubject
      ? relation.relation_type.forward_label
      : relation.relation_type.reverse_label,
    directed: relation.relation_type.directionality === "directed",
    outgoing: isSubject,
  };
}
