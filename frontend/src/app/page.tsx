import Link from "next/link";

import { StartChat } from "@/components/StartChat";
import { Icon, type IconName } from "@/components/ui/Icon";
import { TopBar } from "@/components/ui/Layout";

import styles from "./page.module.css";

const STEPS = [
  {
    title: "Pick a problem",
    text: "Each scenario creates a made-up customer account with its own history.",
  },
  {
    title: "Chat or talk",
    text: "The assistant answers from the help center and looks at that account.",
  },
  {
    title: "Stay in control",
    text: "Nothing changes until you confirm it. Larger actions also need an operator.",
  },
] as const;

// Only what the app does today; no numbers while their evidence is private (decision 53).
const CAPABILITIES: { icon: IconName; title: string; text: string }[] = [
  {
    icon: "book",
    title: "Answers with sources",
    text: "Help center answers list the articles they come from, with the cited text.",
  },
  {
    icon: "check",
    title: "Actions you confirm",
    text: "A credit, a visit or a plan change is proposed first and runs only when you say yes.",
  },
  {
    icon: "person",
    title: "A person approves the big ones",
    text: "Actions above policy, such as a credit over $10, wait for an operator.",
  },
  {
    icon: "mic",
    title: "Voice",
    text: "Talk instead of typing, with a live transcript, where the voice service is running.",
  },
];

export default function Home() {
  return (
    <>
      <TopBar subtitle="Support" demo>
        <Link className={`${styles.consoleLink} ${styles.headerLink}`} href="/console">
          Operator console
        </Link>
      </TopBar>
      <main className={styles.main}>
        <div className={styles.hero}>
          <section className={styles.intro} aria-labelledby="title">
            <h1 id="title" className={styles.title}>
              A support assistant that asks before it acts
            </h1>
            <p className={styles.lead}>
              Chat with the AI support agent of Northwind Fiber, a made-up internet provider:
              it diagnoses problems, explains bills and arranges fixes.
            </p>
          </section>
          <StartChat />
        </div>

        <section className={styles.block} aria-labelledby="how">
          <h2 id="how" className={styles.heading}>
            How it works
          </h2>
          <ol className={styles.steps}>
            {STEPS.map((step, i) => (
              <li key={step.title}>
                <span className={styles.number} aria-hidden="true">
                  {i + 1}
                </span>
                <h3>{step.title}</h3>
                <p>{step.text}</p>
              </li>
            ))}
          </ol>
        </section>

        <section className={styles.block} aria-labelledby="can">
          <h2 id="can" className={styles.heading}>
            What it can do
          </h2>
          <ul className={styles.capabilities}>
            {CAPABILITIES.map((item) => (
              <li key={item.title}>
                <Icon name={item.icon} className={styles.icon} />
                <h3>{item.title}</h3>
                <p>{item.text}</p>
              </li>
            ))}
          </ul>
        </section>
      </main>
      <footer className={styles.footer}>
        <p>
          Everything here is fictional: the company, the customer accounts and their data.
          Please don&apos;t enter real personal details.
        </p>
        <p>
          <Link className={styles.consoleLink} href="/console">
            Operator console
          </Link>{" "}
          (sign-in required)
        </p>
      </footer>
    </>
  );
}
