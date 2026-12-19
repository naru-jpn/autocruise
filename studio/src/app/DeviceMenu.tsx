import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronDown, Smartphone } from "lucide-react";
import { client, StudioError, unwrap } from "../api/client";
import { deviceLabel, type Device, type useInspector } from "../api/inspector";
import { Button, Menu, MenuItem } from "../components/ui/Controls";
import css from "./Inspector.module.css";

type State = ReturnType<typeof useInspector>;

function useDevices() {
  return useQuery({
    queryKey: ["device-choices"],
    gcTime: 0,
    refetchOnWindowFocus: false,
    queryFn: async () => {
      const list = unwrap(await client.GET("/devices", {signal: AbortSignal.timeout(23000)}));
      return list.map(item => ({
        ...item, duplicate: list.some(other =>
          other.serial !== item.serial && deviceLabel(other) === deviceLabel(item)),
      }));
    },
  });
}

function Description({ item }: {item: Device}) {
  const os = item.platform === "ios" ? "iOS" : item.platform === "android" ? "Android" : item.platform;
  const details = [item.name !== item.model && item.name, [os, item.version].join(" ").trim(),
    item.usb ? "USB" : item.kind, item.state === "unauthorized" || item.state === "offline" ? item.state : null];
  return <span className={css.description}>
    <span>{deviceLabel(item)}</span><small>{details.filter(Boolean).join(" · ")}</small>
  </span>;
}

function Devices({ choose, menu }: {choose: State["select"]; menu: boolean}) {
  const query = useDevices();
  const items = query.data ?? [];
  const message = query.isError ? query.error instanceof StudioError ? query.error.message :
    "Could not reach Studio. Try again." : query.isFetching && !items.length ? "Finding devices…" :
    !items.length ? "Connect an unlocked device via USB." : "Select a device to start a read-only preview.";
  return <>
    <div className={css.prompt} role="status">{message}</div>
    {!query.isError && items.map(item => {
      const label = <Description item={item} />;
      return menu ? <MenuItem key={item.serial} onSelect={() => choose(item)}>{label}</MenuItem> :
        <Button key={item.serial} onClick={() => choose(item)}>{label}</Button>;
    })}
    {menu ? <MenuItem disabled={query.isFetching} onSelect={e => {e.preventDefault(); void query.refetch();}}>Refresh devices</MenuItem> :
      <Button variant="quiet" disabled={query.isFetching} onClick={() => query.refetch()}>Refresh devices</Button>}
  </>;
}

export function DeviceMenu({state, reveal}: {state: State; reveal: () => void}) {
  return <Menu trigger={<Button variant="quiet" className={css.switcher}>
    <Smartphone /><span>{state.device ? deviceLabel(state.device) : "Choose device"}</span><ChevronDown />
  </Button>}>
    <Devices menu choose={item => { reveal(); state.select(item); }} />
    {state.device && <MenuItem onSelect={() => state.select(undefined)}>Disconnect</MenuItem>}
  </Menu>;
}

export function ChooseDevice({state}: {state: State}) {
  const [finding, find] = useState(false);
  const {lost, select} = state;
  return <div className={css.center}>
    <Smartphone />
    {lost && !finding ? <>
      <strong role="alert">Lost connection to {deviceLabel(lost)}</strong>
      <p>Check the USB cable and unlock the device. Control and recording are off.</p>
      <Button variant="primary" onClick={() => select(lost)}>Reconnect</Button>
      <Button variant="quiet" onClick={() => find(true)}>Choose another device</Button>
    </> : finding ? <Devices menu={false} choose={select} /> : <>
      <strong>Connect a device</strong>
      <p>Unlock your device and connect it via USB. Live preview starts in Inspect.</p>
      <Button variant="primary" onClick={() => find(true)}>Find devices</Button>
    </>}
  </div>;
}
