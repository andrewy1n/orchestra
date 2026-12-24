import { mount } from "svelte";
import "../app.css";
import { applyTheme, loadTheme } from "../theme";
import Gallery from "./Gallery.svelte";

applyTheme(loadTheme());

mount(Gallery, { target: document.getElementById("app")! });
