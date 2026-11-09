import { Brand } from "@/components/Brand";
import { DemoBanner } from "@/components/DemoBanner";
import { StartChat } from "@/components/StartChat";

import styles from "./page.module.css";

export default function Home() {
  return (
    <>
      <DemoBanner />
      <header className={styles.header}>
        <Brand subtitle="Support" />
      </header>
      <main className={styles.main}>
        <section className={styles.intro} aria-labelledby="title">
          <h1 id="title" className={styles.title}>
            Chat with our support assistant
          </h1>
          <p className={styles.lead}>
            Northwind Fiber is a made-up internet provider, and this is its AI support
            assistant: it answers from the help center and checks your account. Larger
            actions, such as a credit over $10, go to a colleague for approval first.
          </p>
        </section>
        <StartChat />
        <p className={styles.note}>
          Everything here is fictional: the company, the customer accounts and their data.
          Please don&apos;t enter real personal details.
        </p>
      </main>
    </>
  );
}
