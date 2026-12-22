#!/usr/bin/env python3
# Copyright (c) 2009-2015, Dwight Hubbard
# Copyrights licensed under the New BSD License
# See the accompanying LICENSE.txt file for terms.
"""
Digital Loggers Web Power Switch Management

The module provides a python class named
powerswitch that allows managing the web power
switch from python programs.

When run as a script this acts as a command line utility to
manage the DLI Power switch.

Notes
-----
This module has been tested against the following
Digital Loggers Power network power switches:

* WebPowerSwitch II
* WebPowerSwitch III
* WebPowerSwitch IV
* WebPowerSwitch V
* Ethernet Power Controller III

Examples
--------

*Connecting to a Digital Loggers Power switch*

>>> from dlipower import PowerSwitch
>>> switch = PowerSwitch(hostname='lpc.digital-loggers.com', userid='admin', password='4321')

*Getting the power state (status) from the switch*
Printing the switch object will print a table with the
Outlet Number, Name and Power State

>>> switch
DLIPowerSwitch at lpc.digital-loggers.com
Outlet	Name           	State
1	Battery Charger	     OFF
2	K3 Power ON    	     ON
3	Cisco Router   	     OFF
4	WISP access poi	     ON
5	Shack Computer 	     OFF
6	Router         	     OFF
7	2TB Drive      	     ON
8	Cable Modem1   	     ON

*Getting the name and powerswitch of the first outlet*
The PowerSwitch has a series of Outlet objects, they
will display their name and state if printed.

>>> switch[0]
<dlipower_outlet 'Traffic light:OFF'>

*Renaming the first outlet*
Changing the "name" attribute of an outlet will
rename the outlet on the powerswitch.

>>> switch[0].name = 'Battery Charger'
>>> switch[0]
<dlipower_outlet 'Battery Charger:OFF'>

*Turning the first outlet on*
Individual outlets can be accessed uses normal
list slicing operators.

>>> switch[0].on()
False
>>> switch[0]
<dlipower_outlet 'Battery Charger:ON'>

*Turning all outlets off*
The PowerSwitch() object supports iterating over
the available outlets.

>>> for outlet in switch:
...     outlet.off()
...
False
False
False
False
False
False
False
False
>>> switch
DLIPowerSwitch at lpc.digital-loggers.com
Outlet	Name           	State
1	Battery Charger	OFF
2	K3 Power ON    	OFF
3	Cisco Router   	OFF
4	WISP access poi	OFF
5	Shack Computer 	OFF
6	Router         	OFF
7	2TB Drive      	OFF
8	Cable Modem1   	OFF
"""

import hashlib
import json
import logging
import multiprocessing
import os

import requests
import requests.exceptions
import urllib3
from urllib.parse import quote

from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# Global settings
TIMEOUT = 20
RETRIES = 3
CYCLETIME = 3
CONFIG_DEFAULTS = {
    "timeout": TIMEOUT,
    "cycletime": CYCLETIME,
    "userid": "admin",
    "password": "4321",
    "hostname": "192.168.0.100",
}
CONFIG_FILE = os.path.expanduser("~/.dlipower.conf")


def _call_it(params):  # pragma: no cover
    """indirect caller for instance methods and multiprocessing"""
    instance, name, args = params
    return getattr(instance, name)(*args)


class DLIPowerException(Exception):
    """
    An error occurred talking the the DLI Power switch
    """

    pass


class Outlet:
    """
    A power outlet class
    """

    use_description = True

    def __init__(self, switch, outlet_number, description=None, state=None):
        self.switch = switch
        self.outlet_number = outlet_number
        self.description = description
        if not description:
            self.description = str(outlet_number)
        self._state = state

    def __unicode__(self):
        name = None
        if self.use_description and self.description:  # pragma: no cover
            name = "%s" % self.description
        if not name:
            name = "%d" % self.outlet_number
        return "%s:%s" % (name, self._state)

    def __str__(self):
        return self.__unicode__()

    def __repr__(self):
        return "<dlipower_outlet '%s'>" % self.__unicode__()

    def _repr_html_(self):  # pragma: no cover
        """Display representation as an html table when running in ipython"""
        return """<table>
    <tr><th>Description</th><th>Outlet Number</th><th>State</th></tr>
    <tr><td>{0:s}</td><td>{1:s}</td><td>{2:s}</td></tr>
</table>""".format(self.description, self.outlet_number, self.state)

    @property
    def state(self):
        """Return the outlet state"""
        return self._state

    @state.setter
    def state(self, value):
        """Set the outlet state"""
        self._state = value
        if value in ["off", "OFF", "0"]:
            self.off()
        if value in ["on", "ON", "1"]:
            self.on()

    def off(self):
        """Turn the outlet off"""
        return self.switch.off(self.outlet_number)

    def on(self):
        """Turn the outlet on"""
        return self.switch.on(self.outlet_number)

    def rename(self, new_name):
        """
        Rename the outlet
        :param new_name: New name for the outlet
        :return:
        """
        return self.switch.set_outlet_name(self.outlet_number, new_name)

    @property
    def name(self):
        """Return the name or description of the outlet"""
        return self.switch.get_outlet_name(self.outlet_number)

    @name.setter
    def name(self, new_name):
        """Set the name of the outlet"""
        self.rename(new_name)


class PowerSwitch:
    """Powerswitch class to manage the Digital Loggers Web power switch"""

    __len = 0
    login_timeout = 2.0
    secure_login = False

    def __init__(
        self,
        userid=None,
        password=None,
        hostname=None,
        timeout=None,
        cycletime=None,
        retries=None,
        use_https=False,
    ):
        """
        Class initialisation
        """
        if not retries:
            retries = RETRIES
        config = self.load_configuration()
        if retries:
            self.retries = retries
        if userid:
            self.userid = userid
        else:
            self.userid = config["userid"]
        if password:
            self.password = password
        else:
            self.password = config["password"]
        if hostname:
            self.hostname = hostname
        else:
            self.hostname = config["hostname"]
        if timeout:
            self.timeout = float(timeout)
        else:
            self.timeout = config["timeout"]
        if cycletime:
            self.cycletime = float(cycletime)
        else:
            self.cycletime = config["cycletime"]
        self.scheme = "http"
        if use_https:
            self.scheme = "https"
        self.base_url = "%s://%s" % (self.scheme, self.hostname)
        self._is_admin = True
        self.session = requests.Session()
        self.login()

    def __len__(self):
        """
        :return: Number of outlets on the switch
        """
        if self.__len == 0:
            outlets = self.statuslist()
            if outlets is None:
                raise DLIPowerException("Unable to read outlet status")
            self.__len = len(outlets)
        return self.__len

    def __repr__(self):
        """
        display the representation
        """
        try:
            outlets = self.statuslist()
        except DLIPowerException:
            outlets = None
        if not outlets:
            return "Digital Loggers Web Powerswitch " "%s (UNCONNECTED)" % self.hostname
        output = "DLIPowerSwitch at %s\n" "Outlet\t%-15.15s\tState\n" % (
            self.hostname,
            "Name",
        )
        for item in outlets:
            output += "%d\t%-15.15s\t%s\n" % (item[0], item[1], item[2])
        return output

    def _repr_html_(self):
        """
        __repr__ in an html table format
        """
        try:
            outlets = self.statuslist()
        except DLIPowerException:
            outlets = None
        if not outlets:
            return "Digital Loggers Web Powerswitch " "%s (UNCONNECTED)" % self.hostname
        output = (
            "<table>"
            '<tr><th colspan="3">DLI Web Powerswitch at %s</th></tr>'
            "<tr>"
            "<th>Outlet Number</th>"
            "<th>Outlet Name</th>"
            "<th>Outlet State</th></tr>\n" % self.hostname
        )
        for item in outlets:
            output += "<tr><td>%d</td><td>%s</td><td>%s</td></tr>\n" % (
                item[0],
                item[1],
                item[2],
            )
        output += "</table>\n"
        return output

    def __getitem__(self, index):
        outlets = []
        statuslist = self.statuslist()
        if statuslist is None:
            raise DLIPowerException("Unable to read outlet status")
        if isinstance(index, slice):
            status = statuslist[index]
        else:
            status = [statuslist[index]]
        for outlet_status in status:
            power_outlet = Outlet(
                switch=self,
                outlet_number=outlet_status[0],
                description=outlet_status[1],
                state=outlet_status[2],
            )
            outlets.append(power_outlet)
        if len(outlets) == 1:
            return outlets[0]
        return outlets

    def login(self):
        self.secure_login = False
        self.session = requests.Session()
        try:
            response = self.session.get(
                self.base_url,
                verify=False,
                timeout=self.login_timeout,
                allow_redirects=False,
            )
            if response.is_redirect:
                self.base_url = response.headers["Location"].rstrip("/")
                logger.debug(f"Redirecting to: {self.base_url}")
                response = self.session.get(
                    self.base_url, verify=False, timeout=self.login_timeout
                )
        except requests.exceptions.RequestException:
            self.session = None
            return
        soup = BeautifulSoup(response.text, "html.parser")
        fields = {}
        for field in soup.find_all("input"):
            name = field.get("name", None)
            value = field.get("value", "")
            if name:
                fields[name] = value

        if "Challenge" not in fields:
            # Older switches use HTTP authentication instead of a login form.
            self.session = None
            return

        fields["Username"] = self.userid
        fields["Password"] = self.password

        form_response = (
            fields["Challenge"]
            + fields["Username"]
            + fields["Password"]
            + fields["Challenge"]
        )

        m = hashlib.md5()  # nosec - The switch we are talking to uses md5 hashes
        m.update(form_response.encode())
        data = {
            "Username": fields["Username"],
            "Password": m.hexdigest(),
            "Challenge": fields["Challenge"],
        }
        headers = {"Content-Type": "application/x-www-form-urlencoded"}

        try:
            response = self.session.post(
                "%s/login.tgi" % self.base_url,
                headers=headers,
                data=data,
                timeout=self.timeout,
                verify=False,
            )
        except requests.exceptions.RequestException:
            self.secure_login = False
            self.session = None
            return

        if response.status_code == 200:
            if "Set-Cookie" in response.headers:
                self.secure_login = True

    @staticmethod
    def load_configuration():
        """Return a configuration dictionary"""
        if os.path.isfile(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, encoding="utf-8") as file_h:
                    return json.load(file_h)
            except ValueError:
                pass
        return CONFIG_DEFAULTS.copy()

    def save_configuration(self):
        """Update the configuration file with the object's settings"""
        # Get the configuration from the config file or set to the defaults
        config = self.load_configuration()

        # Overwrite the objects configuration over the existing config values
        config["userid"] = self.userid
        config["password"] = self.password
        config["hostname"] = self.hostname
        config["timeout"] = self.timeout

        # Write it to disk
        with open(CONFIG_FILE, "w", encoding="utf-8") as file_h:
            # Restrict access before writing the password.
            if hasattr(os, "fchmod"):
                os.fchmod(file_h.fileno(), 0o0600)
            json.dump(config, file_h, sort_keys=True, indent=4)

    def verify(self):
        """Verify we can reach the switch, returns true if ok"""
        try:
            return bool(self.geturl())
        except DLIPowerException:
            return False

    def geturl(self, url="index.htm"):
        """
        Get a protected powerswitch page. Raise DLIPowerException on failure.
        """
        full_url = "%s/%s" % (self.base_url, url)
        last_error = None
        status_code = None
        logger.debug(f"Requesting url: {full_url}")
        for i in range(0, self.retries):
            try:
                if self.secure_login and self.session:
                    request = self.session.get(
                        full_url,
                        timeout=self.timeout,
                        verify=False,
                        allow_redirects=True,
                    )
                else:
                    request = requests.get(
                        full_url,
                        auth=(
                            self.userid,
                            self.password,
                        ),
                        timeout=self.timeout,
                        verify=False,
                        allow_redirects=True,
                    )  # nosec
            except requests.exceptions.RequestException as error:
                last_error = error
                status_code = None
                logger.warning(
                    "Request failed - %d retries left: %s", self.retries - i - 1, error
                )
                continue
            last_error = None
            status_code = request.status_code
            logger.debug("Response code: %s", status_code)
            if status_code == 200:
                return request.content
        message = f"Communication failure with {self.hostname}"
        if status_code is not None:
            message += f" (HTTP {status_code})"
        raise DLIPowerException(message) from last_error

    def determine_outlet(self, outlet=None):
        """Get the correct outlet number from the outlet passed in, this
        allows specifying the outlet by the name and making sure the
        returned outlet is an int
        """
        outlets = self.statuslist()
        if outlets is None:
            raise DLIPowerException("Unable to read outlet status")
        if isinstance(outlet, str):
            for plug in outlets:
                plug_name = plug[1]
                if plug_name and plug_name.strip() == outlet.strip():
                    return int(plug[0])
        try:
            outlet_int = int(outlet)
        except (TypeError, ValueError, OverflowError) as error:
            raise DLIPowerException("Outlet name '%s' unknown" % outlet) from error
        if outlet_int > 0 and any(int(plug[0]) == outlet_int for plug in outlets):
            return outlet_int
        raise DLIPowerException("Outlet number %d out of range" % outlet_int)

    def get_outlet_name(self, outlet=0):
        """Return the name of the outlet"""
        outlet = self.determine_outlet(outlet)
        outlets = self.statuslist()
        if outlets and outlet:
            for plug in outlets:
                if int(plug[0]) == outlet:
                    return plug[1]
        return "Unknown"

    def set_outlet_name(self, outlet=0, name="Unknown"):
        """Set the name of an outlet"""
        outlet = self.determine_outlet(outlet)
        self.geturl(url="unitnames.cgi?outname%s=%s" % (outlet, quote(name)))
        return self.get_outlet_name(outlet) == name

    def off(self, outlet=0):
        """Turn off a power to an outlet
        False = Success
        True = Fail
        """
        self.geturl(url="outlet?%d=OFF" % self.determine_outlet(outlet))
        return self.status(outlet) != "OFF"

    def on(self, outlet=0):
        """Turn on power to an outlet
        False = Success
        True = Fail
        """
        self.geturl(url="outlet?%d=ON" % self.determine_outlet(outlet))
        return self.status(outlet) != "ON"

    def cycle(self, outlet=0):
        """Cycle power using the switch's native command, or turn on an off outlet.

        False means the command succeeded, True means the operation failed.
        Communication failures raise DLIPowerException. The switch performs
        the cycle asynchronously after accepting the command.
        """
        state = self.status(outlet)
        if state == "OFF":
            return self.on(outlet)
        if state != "ON":
            return True
        return self.geturl(url="outlet?%d=CCL" % self.determine_outlet(outlet)) is None

    def statuslist(self):
        """Return the status of all outlets in a list,
        each item will contain 3 items plugnumber, hostname and state"""
        outlets = []
        url = self.geturl("index.htm")
        if not url:
            return None
        soup = BeautifulSoup(url, "html.parser")
        # Get the root of the table containing the port status info
        try:
            root = soup.find_all("td", string="1")[0].parent.parent.parent
        except IndexError:
            # Finding the root of the table with the outlet info failed
            # try again assuming we're seeing the table for a user
            # account instead of the admin account (tables are different)
            try:
                self._is_admin = False
                root = soup.find_all("th", string="#")[0].parent.parent.parent
            except IndexError:
                return None
        for temp in root.find_all("tr"):
            columns = temp.find_all("td")
            if len(columns) == 5:
                plugnumber = columns[0].string
                hostname = columns[1].string
                state = columns[2].find("font").string.upper()
                outlets.append([int(plugnumber), hostname, state])
        if self.__len == 0:
            self.__len = len(outlets)
        return outlets

    def printstatus(self):
        """Print the status off all the outlets as a table to stdout"""
        try:
            outlets = self.statuslist()
        except DLIPowerException:
            outlets = None
        if not outlets:
            print("Unable to communicate to the Web power switch at %s" % self.hostname)
            return None
        print("Outlet\t%-15.15s\tState" % "Name")
        for item in outlets:
            print("%d\t%-15.15s\t%s" % (item[0], item[1], item[2]))
        return

    def status(self, outlet=1):
        """
        Return the status of an outlet, returned value will be one of:
        ON, OFF, Unknown
        """
        outlet = self.determine_outlet(outlet)
        outlets = self.statuslist()
        if outlets and outlet:
            for plug in outlets:
                if plug[0] == outlet:
                    return plug[2]
        return "Unknown"

    def command_on_outlets(self, command, outlets):
        """
        If a single outlet is passed, handle it as a single outlet and
        pass back the return code.  Otherwise run the operation on multiple
        outlets in parallel the return code will be failure if any operation
        fails.  Operations that return a string will return a list of strings.
        """
        if len(outlets) == 1:
            result = getattr(self, command)(outlets[0])
            if isinstance(result, bool):
                return result
            else:
                return [result]
        with multiprocessing.Pool(processes=len(outlets)) as pool:
            result = list(
                pool.imap(
                    _call_it,
                    [(self, command, (outlet,)) for outlet in outlets],
                    chunksize=1,
                )
            )
        if isinstance(result[0], bool):
            for value in result:
                if value:
                    return True
            return result[0]
        return result


if __name__ == "__main__":  # pragma: no cover
    PowerSwitch().printstatus()
