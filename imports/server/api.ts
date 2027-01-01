import express from "express";
import authenticator from "./api/authenticator";
import hunts from "./api/resources/hunts";
import scraperStates from "./api/resources/scraperStates";
import users from "./api/resources/users";

const api = express();
api.use(authenticator);
api.use("/users", users);
// Before the other hunt resources, since it accepts larger requests
api.use("/hunts", scraperStates);
api.use("/hunts", hunts);

export default api;
