import { apiGet, apiPost, apiPut, apiPatch, apiDelete, withQuery } from "../../api/client";
import { Person } from "../../api/types";
import {
  PrincipalPersonResponse,
  PersonCandidate,
  PersonCandidateDetail,
  PersonDetail,
  DuplicatesResponse,
  SyncPeopleResponse,
  PeopleMergePreviewResponse,
  DeletePersonResponse,
  PersonRelationType,
  PersonRelationTypeCreateRequest,
  PersonRelationTypeUpdateRequest,
  PersonRelation,
  PersonRelationCreateRequest,
  PersonRelationUpdateRequest,
  PersonRelationEvidenceCreateRequest,
  PersonRelationEvidenceUpdateRequest,
  PersonRelationListParams,
  PersonRelationSummaryListResponse,
  RelationDuplicateMergeResponse,
  PersonPropertyDefinition,
  PersonPropertyDefinitionCreateRequest,
  PersonPropertyDefinitionUpdateRequest,
  PersonPropertyValue,
  PersonPropertyValueCreateRequest,
  PersonPropertyValueUpdateRequest,
  PersonPropertyBulkSaveRequest,
  PersonPropertyDefinitionDeleteResponse,
  PersonPropertyValueDeleteResponse,
  LineIdentity,
  LineIdentityCreateRequest,
  LineIdentityListResponse,
  LineIdentityStatus,
  LineIdentitySuggestionResponse,
  LineRoom,
  LineRoomListResponse,
  LineRoomSender,
  LineRoomSenderListResponse,
} from "./types";

const PEOPLE_API = "/api/v1/people";
const RELATION_TYPES_API = "/api/v1/person-relation-types";
const PROPERTY_DEFINITIONS_API = "/api/v1/person-property-definitions";
const RELATIONS_API = "/api/v1/person-relations";
const EVIDENCE_API = "/api/v1/person-relation-evidence";
const LINE_IDENTITIES_API = "/api/v1/line-identities";
const LINE_ROOMS_API = "/api/v1/line-rooms";

export async function fetchLineIdentities(params: {
  status?: LineIdentityStatus;
  personId?: string;
} = {}): Promise<LineIdentity[]> {
  const response = await apiGet<LineIdentityListResponse>(
    withQuery(LINE_IDENTITIES_API, {
      status: params.status,
      person_id: params.personId,
    })
  );
  return response.identities;
}

export async function suggestLineIdentities(): Promise<LineIdentity[]> {
  const response = await apiPost<LineIdentitySuggestionResponse>(
    `${LINE_IDENTITIES_API}/suggestions`,
    {}
  );
  return response.created;
}

export async function createLineIdentity(
  request: LineIdentityCreateRequest
): Promise<LineIdentity> {
  return apiPost<LineIdentity>(LINE_IDENTITIES_API, request);
}

export async function confirmLineIdentity(identityId: string): Promise<LineIdentity> {
  return apiPost<LineIdentity>(
    `${LINE_IDENTITIES_API}/${encodeURIComponent(identityId)}/confirm`,
    {}
  );
}

export async function ignoreLineIdentity(identityId: string): Promise<LineIdentity> {
  return apiPost<LineIdentity>(
    `${LINE_IDENTITIES_API}/${encodeURIComponent(identityId)}/ignore`,
    {}
  );
}

export async function reopenLineIdentity(identityId: string): Promise<LineIdentity> {
  return apiPost<LineIdentity>(
    `${LINE_IDENTITIES_API}/${encodeURIComponent(identityId)}/reopen`,
    {}
  );
}

export async function fetchLineRooms(): Promise<LineRoom[]> {
  const response = await apiGet<LineRoomListResponse>(LINE_ROOMS_API);
  return response.rooms;
}

export async function fetchLineRoomSenders(roomKey: string): Promise<LineRoomSender[]> {
  const response = await apiGet<LineRoomSenderListResponse>(
    withQuery(`${LINE_ROOMS_API}/senders`, { room_key: roomKey })
  );
  return response.senders;
}

export async function fetchCandidates(status: "unresolved" | "rejected" = "unresolved"): Promise<PersonCandidate[]> {
  return apiGet<PersonCandidate[]>(withQuery(`${PEOPLE_API}/candidates`, { status }));
}

export async function rejectCandidate(candidateId: string): Promise<void> {
  await apiPost(`${PEOPLE_API}/candidates/${encodeURIComponent(candidateId)}/reject`, {});
}

export async function reopenCandidate(candidateId: string): Promise<void> {
  await apiPost(`${PEOPLE_API}/candidates/${encodeURIComponent(candidateId)}/reopen`, {});
}

export async function fetchPrincipalPerson(): Promise<PrincipalPersonResponse> {
  return apiGet<PrincipalPersonResponse>(`${PEOPLE_API}/principal`);
}

export async function setPrincipalPerson(personId: string): Promise<PrincipalPersonResponse> {
  return apiPut<PrincipalPersonResponse>(`${PEOPLE_API}/principal`, {
    person_id: personId,
  });
}

export async function unsetPrincipalPerson(): Promise<void> {
  await apiDelete(`${PEOPLE_API}/principal`);
}

export async function fetchPeople(): Promise<Person[]> {
  return apiGet<Person[]>(PEOPLE_API);
}

export async function fetchDuplicates(): Promise<DuplicatesResponse> {
  return apiGet<DuplicatesResponse>(`${PEOPLE_API}/duplicates`);
}

export async function fetchVaultReport(): Promise<SyncPeopleResponse> {
  return apiGet<SyncPeopleResponse>(`${PEOPLE_API}/vault-report`);
}

export async function fetchCandidateDetail(candidateId: string): Promise<PersonCandidateDetail> {
  return apiGet<PersonCandidateDetail>(`${PEOPLE_API}/candidates/${encodeURIComponent(candidateId)}`);
}

export async function fetchPersonDetail(personId: string): Promise<PersonDetail> {
  return apiGet<PersonDetail>(`${PEOPLE_API}/${encodeURIComponent(personId)}`);
}

export async function assignCandidateSummary(
  candidateId: string,
  summaryId: string,
  targetPersonId: string
): Promise<void> {
  await apiPost(
    `${PEOPLE_API}/candidates/${encodeURIComponent(candidateId)}/summaries/${encodeURIComponent(summaryId)}/assign`,
    {
      target_person_id: targetPersonId,
    }
  );
}

export async function updatePerson(
  personId: string,
  displayName: string,
  aliases: string[]
): Promise<PersonDetail> {
  return apiPatch<PersonDetail>(`${PEOPLE_API}/${encodeURIComponent(personId)}`, {
    display_name: displayName,
    aliases,
  });
}

export async function deletePerson(personId: string): Promise<DeletePersonResponse> {
  return apiDelete<DeletePersonResponse>(`${PEOPLE_API}/${encodeURIComponent(personId)}`);
}

export async function resolveCandidate(
  candidateId: string,
  targetPersonId: string
): Promise<void> {
  await apiPost(`${PEOPLE_API}/candidates/${encodeURIComponent(candidateId)}/resolve`, {
    target_person_id: targetPersonId,
  });
}

export async function getMergePreview(
  fromPersonId: string,
  toPersonId: string
): Promise<PeopleMergePreviewResponse> {
  return apiPost<PeopleMergePreviewResponse>(`${PEOPLE_API}/merge/preview`, {
    from_person_id: fromPersonId,
    to_person_id: toPersonId,
  });
}

export async function executeMerge(fromPersonId: string, toPersonId: string): Promise<void> {
  await apiPost(`${PEOPLE_API}/merge`, {
    from_person_id: fromPersonId,
    to_person_id: toPersonId,
  });
}

export async function deleteAlias(personId: string, normalizedName: string): Promise<PersonDetail> {
  return apiDelete<PersonDetail>(
    withQuery(`${PEOPLE_API}/${encodeURIComponent(personId)}/aliases`, {
      normalized_name: normalizedName,
    })
  );
}

export async function promoteCandidate(
  candidateId: string,
  displayName: string
): Promise<PersonDetail> {
  return apiPost<PersonDetail>(`${PEOPLE_API}/candidates/${encodeURIComponent(candidateId)}/promote`, {
    display_name: displayName,
  });
}

export async function syncPeople(): Promise<SyncPeopleResponse> {
  return apiPost<SyncPeopleResponse>(`${PEOPLE_API}/sync`, {});
}

export async function fetchPersonRelationTypes(): Promise<PersonRelationType[]> {
  return apiGet<PersonRelationType[]>(RELATION_TYPES_API);
}

export async function createPersonRelationType(
  req: PersonRelationTypeCreateRequest
): Promise<PersonRelationType> {
  return apiPost<PersonRelationType>(RELATION_TYPES_API, req);
}

export async function updatePersonRelationType(
  relationTypeId: string,
  req: PersonRelationTypeUpdateRequest
): Promise<PersonRelationType> {
  return apiPatch<PersonRelationType>(`${RELATION_TYPES_API}/${encodeURIComponent(relationTypeId)}`, req);
}

export async function fetchPersonRelations(
  personId: string
): Promise<PersonRelation[]> {
  const url = `${PEOPLE_API}/${encodeURIComponent(personId)}/relations`;
  return apiGet<PersonRelation[]>(url);
}

export async function fetchPersonRelationList(
  params: PersonRelationListParams = {}
): Promise<PersonRelationSummaryListResponse> {
  return apiGet<PersonRelationSummaryListResponse>(
    withQuery(RELATIONS_API, { ...params })
  );
}

export async function fetchPersonRelationDetail(
  relationId: string
): Promise<PersonRelation> {
  return apiGet<PersonRelation>(
    `${RELATIONS_API}/${encodeURIComponent(relationId)}`
  );
}

export async function createPersonRelation(
  personId: string,
  req: PersonRelationCreateRequest
): Promise<RelationDuplicateMergeResponse> {
  return apiPost<RelationDuplicateMergeResponse>(`${PEOPLE_API}/${encodeURIComponent(personId)}/relations`, req);
}

export async function updatePersonRelation(
  relationId: string,
  req: PersonRelationUpdateRequest
): Promise<RelationDuplicateMergeResponse> {
  return apiPatch<RelationDuplicateMergeResponse>(`${RELATIONS_API}/${encodeURIComponent(relationId)}`, req);
}

export async function deletePersonRelation(relationId: string): Promise<void> {
  await apiDelete(`${RELATIONS_API}/${encodeURIComponent(relationId)}`);
}

export async function addRelationEvidence(
  relationId: string,
  req: PersonRelationEvidenceCreateRequest
): Promise<PersonRelation> {
  return apiPost<PersonRelation>(`${RELATIONS_API}/${encodeURIComponent(relationId)}/evidence`, req);
}

export async function updateRelationEvidence(
  evidenceId: string,
  req: PersonRelationEvidenceUpdateRequest
): Promise<PersonRelation> {
  return apiPatch<PersonRelation>(`${EVIDENCE_API}/${encodeURIComponent(evidenceId)}`, req);
}

export async function deleteRelationEvidence(evidenceId: string): Promise<void> {
  await apiDelete(`${EVIDENCE_API}/${encodeURIComponent(evidenceId)}`);
}

export async function fetchPropertyDefinitions(): Promise<PersonPropertyDefinition[]> {
  return apiGet<PersonPropertyDefinition[]>(PROPERTY_DEFINITIONS_API);
}

export async function createPropertyDefinition(
  req: PersonPropertyDefinitionCreateRequest
): Promise<PersonPropertyDefinition> {
  return apiPost<PersonPropertyDefinition>(PROPERTY_DEFINITIONS_API, req);
}

export async function updatePropertyDefinition(
  propertyDefinitionId: string,
  req: PersonPropertyDefinitionUpdateRequest
): Promise<PersonPropertyDefinition> {
  return apiPatch<PersonPropertyDefinition>(
    `${PROPERTY_DEFINITIONS_API}/${encodeURIComponent(propertyDefinitionId)}`,
    req
  );
}

export async function deletePropertyDefinition(
  propertyDefinitionId: string
): Promise<PersonPropertyDefinitionDeleteResponse> {
  return apiDelete<PersonPropertyDefinitionDeleteResponse>(
    `${PROPERTY_DEFINITIONS_API}/${encodeURIComponent(propertyDefinitionId)}`
  );
}

export async function fetchPersonProperties(
  personId: string
): Promise<PersonPropertyValue[]> {
  return apiGet<PersonPropertyValue[]>(
    `${PEOPLE_API}/${encodeURIComponent(personId)}/properties`
  );
}

export async function createPersonPropertyValue(
  personId: string,
  req: PersonPropertyValueCreateRequest
): Promise<PersonPropertyValue> {
  return apiPost<PersonPropertyValue>(
    `${PEOPLE_API}/${encodeURIComponent(personId)}/properties`,
    req
  );
}

export async function updatePersonPropertyValue(
  personId: string,
  propertyValueId: string,
  req: PersonPropertyValueUpdateRequest
): Promise<PersonPropertyValue> {
  return apiPatch<PersonPropertyValue>(
    `${PEOPLE_API}/${encodeURIComponent(personId)}/properties/${encodeURIComponent(propertyValueId)}`,
    req
  );
}

export async function deletePersonPropertyValue(
  personId: string,
  propertyValueId: string
): Promise<PersonPropertyValueDeleteResponse> {
  return apiDelete<PersonPropertyValueDeleteResponse>(
    `${PEOPLE_API}/${encodeURIComponent(personId)}/properties/${encodeURIComponent(propertyValueId)}`
  );
}

export async function replacePersonPropertyValues(
  personId: string,
  propertyDefinitionId: string,
  req: PersonPropertyBulkSaveRequest
): Promise<PersonPropertyValue[]> {
  return apiPut<PersonPropertyValue[]>(
    `${PEOPLE_API}/${encodeURIComponent(personId)}/properties/by-definition/${encodeURIComponent(propertyDefinitionId)}`,
    req
  );
}
