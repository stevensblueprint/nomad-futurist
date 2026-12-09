"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { fetchAuthSession } from "aws-amplify/auth";
import "../../lib/auth/amplify-config";
import { isFounder as hasFounderGroup } from "@/lib/roles";
import styles from "../Home.module.css";
import StartupNews from "@/components/news/StartupNews";

export default function Home() {
  const router = useRouter();
  const [isFounder, setIsFounder] = useState(false);

  useEffect(() => {
    let active = true;

    void fetchAuthSession()
      .then((session) => {
        const groups =
          session.tokens?.idToken?.payload["cognito:groups"];

        if (active) setIsFounder(hasFounderGroup(groups));
      })
      .catch(() => {
        if (active) setIsFounder(false);
      });

    return () => {
      active = false;
    };
  }, []);

  return (
    <main className={styles.page}>
      <div className={styles.content}>
        <h1>Home</h1>

        {isFounder && (
          <div className={styles.actions}>
            <button
              className={styles.registerButton}
              type="button"
              onClick={() => router.push("/registration")}
            >
              Register your project
            </button>
            <Link className={styles.registerButton} href="/projects">
              View my projects
            </Link>
          </div>
        )}
        <StartupNews />
      </div>
    </main>
  );
}
