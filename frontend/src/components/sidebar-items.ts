import { CreditCard, Home, HandCoins, Settings, Users } from "lucide-react"

// Sidebar menu items
export const sidebarItems = [
  {
    title: "Dashboard",
    url: "/dashboard",
    icon: Home,
  },
  {
    title: "Expenses",
    url: "/expenses",
    icon: HandCoins,
  },
  {
    title: "Shared expenses",
    url: "/groups",
    icon: Users,
  },
  {
    title: "Accounts & Cards",
    url: "/accountscards",
    icon: CreditCard,
  },
  {
    title: "Settings",
    url: "/settings",
    icon: Settings,
  },
  // Add this here to show the page title, but not to be added in the Dashboard
  {
    title: "Profile",
    url: "/profile",
    icon: Settings,
  },
]