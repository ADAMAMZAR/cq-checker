import type { CostAnalyticsData } from "@/types";

export type CostSubTab = "cq" | "chatbot" | "ingestion";

export type CqCostData = NonNullable<CostAnalyticsData["cq_checker"]>;
export type ChatbotCostData = NonNullable<CostAnalyticsData["chatbot"]>;
export type IngestionCostData = NonNullable<CostAnalyticsData["ingestion"]>;

export interface MasterCostHeaderProps {
  masterMyr: number;
  masterUsd: number;
  cqData: CqCostData;
  chatData: ChatbotCostData;
  ingestData: IngestionCostData;
}

export interface CqCostTabProps {
  isLoading: boolean;
  cqData: CqCostData;
  searchQuery: string;
}

export interface ChatbotCostTabProps {
  isLoading: boolean;
  chatData: ChatbotCostData;
  searchQuery: string;
}

export interface IngestionCostTabProps {
  isLoading: boolean;
  ingestData: IngestionCostData;
  searchQuery: string;
}
