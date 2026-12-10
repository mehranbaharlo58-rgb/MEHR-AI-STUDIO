export type MemoryKind =
  | "profile" | "preference" | "fact" | "project"
  | "interaction_summary" | "skill" | "workflow" | "document_chunk";

export type MemorySource = "user_explicit" | "conversation" | "imported_file" | "gmail";
export type ConsentStatus = "pending" | "approved" | "rejected";

export interface MemoryRecord {
  id: string;
  userId: string;
  kind: MemoryKind;
  content: string;
  contentHash: string;
  source: MemorySource;
  confidence: number;
  createdAt: number;
  updatedAt: number;
  revision: number;
  consentStatus: ConsentStatus;
  deletedAt?: number;
  sourceRef?: string;
  tags: string[];
}

export interface NewMemoryRecord {
  userId: string;
  kind: MemoryKind;
  content: string;
  source: MemorySource;
  confidence?: number;
  consentStatus?: ConsentStatus;
  sourceRef?: string;
  tags?: string[];
}

export interface CommunicationProfile {
  userId: string;
  language: string;
  dialect?: string;
  accentFeatures: string[];
  vocabulary: string[];
  preferredPhrases: string[];
  formality: number;
  humorStyle?: string;
  responseLength: "short" | "balanced" | "detailed";
  tonePreferences: string[];
  confidence: number;
  updatedAt: number;
  consentStatus: ConsentStatus;
}

export interface MemoryTombstone {
  id: string;
  userId: string;
  deletedAt: number;
  revision: number;
}
