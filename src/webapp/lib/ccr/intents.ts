import intentsJson from "./intents.json";

export interface Intent {
  id: number;
  name: string;
  label: string;
  domain: string;
}

export const INTENTS: Intent[] = intentsJson as Intent[];
export const INTENT_LABELS: string[] = INTENTS.map((i) => i.label);
export const domainOf = (i: number): string => INTENTS[i].domain;

const DOMAIN_NAMES: Record<string, string> = {
  banking: "Banking",
  credit_cards: "Credit cards",
  kitchen_and_dining: "Kitchen & dining",
  home: "Home",
  auto_and_commute: "Auto & commute",
  travel: "Travel",
  utility: "Utility",
  work: "Work",
  small_talk: "Small talk",
  meta: "Assistant & meta",
};

export const domainName = (d: string): string => DOMAIN_NAMES[d] ?? d.replace(/_/g, " ");
export const intentName = (i: number): string => {
  const l = INTENTS[i]?.label ?? "";
  return l.charAt(0).toUpperCase() + l.slice(1);
};
