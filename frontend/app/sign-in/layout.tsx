import PublicOnly from "../../components/auth/PublicOnly";

export default function Layout({ children }: { children: React.ReactNode }) {
  return <PublicOnly>{children}</PublicOnly>;
}